"""模板/表单侧面板：只编辑定义，不负责填写。

视图只发回调：on_save(name, fields)、on_delete(name)、on_close()。
存储与投递在 palette / templates 里；这样新增字段类型不需要改窗口。
"""

from __future__ import annotations

import logging

from . import template_schema as schema

logger = logging.getLogger(__name__)

TYPE_LABELS = [
    ("文本", "text"),
    ("多行", "multiline"),
    ("密码", "secret"),
    ("选择", "select"),
    ("勾选", "checkbox"),
]


class TemplateEditorPanel:
    """用组合方式搭一个 NSPanel；不继承 NSWindow，避免 PyObjC 类注册问题。"""

    def __init__(self, on_save, on_delete, on_close):
        self.on_save = on_save
        self.on_delete = on_delete
        self.on_close = on_close
        self.window = None
        self._rows = []
        self._name = None
        self._status = None
        self._stack = None
        self._name_field = None

    # ── 生命周期 ──────────────────────────────────────────────

    def open(self, template: dict | None, near: tuple[float, float, float, float]):
        from AppKit import (
            NSBackingStoreBuffered,
            NSButton,
            NSMakeRect,
            NSPanel,
            NSScrollView,
            NSStackView,
            NSTextField,
            NSWindowStyleMaskClosable,
            NSWindowStyleMaskTitled,
        )

        self._name = (template or {}).get("name") or ""
        width, height = 380, 520
        x, y = near[0] + near[2] + 10, near[1]
        win = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, width, height),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered,
            False,
        )
        win.setTitle_("模板编辑")
        win.setReleasedWhenClosed_(False)
        win.setLevel_(3)  # floating，跟着 palette
        self.window = win
        content = win.contentView()

        self._name_field = NSTextField.alloc().initWithFrame_(
            NSMakeRect(16, height - 56, width - 32, 24)
        )
        self._name_field.setStringValue_(self._name)
        self._name_field.setPlaceholderString_("模板名称")
        content.addSubview_(self._name_field)

        scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(16, 70, width - 32, height - 140)
        )
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        self._stack = NSStackView.alloc().initWithFrame_(
            NSMakeRect(0, 0, width - 32, 10)
        )
        self._stack.setOrientation_(1)  # vertical
        self._stack.setSpacing_(8)
        self._stack.setAlignment_(1)  # leading
        scroll.setDocumentView_(self._stack)
        content.addSubview_(scroll)

        add = NSButton.buttonWithTitle_target_action_("+ 添加字段", self, "addPressed:")
        add.setFrame_(NSMakeRect(16, 34, 110, 28))
        content.addSubview_(add)
        save = NSButton.buttonWithTitle_target_action_("保存", self, "savePressed:")
        save.setFrame_(NSMakeRect(width - 190, 34, 80, 28))
        content.addSubview_(save)
        cancel = NSButton.buttonWithTitle_target_action_("取消", self, "cancelPressed:")
        cancel.setFrame_(NSMakeRect(width - 100, 34, 80, 28))
        content.addSubview_(cancel)
        self._status = NSTextField.labelWithString_("")
        self._status.setFrame_(NSMakeRect(140, 38, width - 340, 20))
        content.addSubview_(self._status)

        for field in (template or {}).get("fields") or []:
            self._add_row(field)
        if not self._rows and template is None:
            self._add_row({"label": "账号", "type": "text"})
        win.makeKeyAndOrderFront_(None)
        win.makeFirstResponder_(self._name_field)
        return win

    def close(self):
        if self.window is not None:
            self.window.orderOut_(None)
            self.window = None
        if self.on_close:
            self.on_close()

    # ── 行 ────────────────────────────────────────────────────

    def _add_row(self, field=None):
        from AppKit import (
            NSButton,
            NSMakeRect,
            NSPopUpButton,
            NSStackView,
            NSTextField,
        )

        field = schema.normalize_field(field or {"label": "", "type": "text"})
        row = NSStackView.alloc().initWithFrame_(NSMakeRect(0, 0, 340, 28))
        row.setOrientation_(0)  # horizontal
        row.setSpacing_(6)

        label = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 110, 24))
        label.setStringValue_(field.get("label") or "")
        label.setPlaceholderString_("字段名")
        row.addArrangedSubview_(label)

        popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 92, 24), False)
        popup.addItemsWithTitles_([t for t, _ in TYPE_LABELS])
        types = [t for _, t in TYPE_LABELS]
        popup.selectItemAtIndex_(types.index(field.get("type", "text")))
        row.addArrangedSubview_(popup)

        opts = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 86, 24))
        opts.setStringValue_(",".join(field.get("options") or []))
        opts.setPlaceholderString_("选项,逗号")
        row.addArrangedSubview_(opts)

        up = NSButton.buttonWithTitle_target_action_("↑", self, "moveUp:")
        up.setFrame_(NSMakeRect(0, 0, 24, 24))
        row.addArrangedSubview_(up)
        down = NSButton.buttonWithTitle_target_action_("↓", self, "moveDown:")
        down.setFrame_(NSMakeRect(0, 0, 24, 24))
        row.addArrangedSubview_(down)
        delete = NSButton.buttonWithTitle_target_action_("×", self, "deleteRow:")
        delete.setFrame_(NSMakeRect(0, 0, 24, 24))
        row.addArrangedSubview_(delete)

        self._stack.addArrangedSubview_(row)
        self._rows.append(
            {"row": row, "label": label, "type": popup, "options": opts,
             "up": up, "down": down, "delete": delete}
        )
        for button in (up, down, delete):
            button.setTag_(len(self._rows) - 1)
        self._resize_stack()

    def _index_of(self, sender):
        return int(sender.tag())

    def _retag(self):
        for i, row in enumerate(self._rows):
            for key in ("up", "down", "delete"):
                if key in row:
                    row[key].setTag_(i)

    def _resize_stack(self):
        self._stack.setFrameSize_((340, max(1, len(self._rows)) * 36))

    def addPressed_(self, sender):
        self._add_row({"label": "", "type": "text"})

    def moveUp_(self, sender):
        i = self._index_of(sender)
        if i > 0:
            self._rows[i - 1], self._rows[i] = self._rows[i], self._rows[i - 1]
            self._rebuild_stack()

    def moveDown_(self, sender):
        i = self._index_of(sender)
        if 0 <= i < len(self._rows) - 1:
            self._rows[i + 1], self._rows[i] = self._rows[i], self._rows[i + 1]
            self._rebuild_stack()

    def deleteRow_(self, sender):
        i = self._index_of(sender)
        if 0 <= i < len(self._rows):
            row = self._rows.pop(i)
            self._stack.removeArrangedSubview_(row["row"])
            row["row"].removeFromSuperview()
            self._retag()
            self._resize_stack()

    def _rebuild_stack(self):
        for row in self._rows:
            self._stack.removeArrangedSubview_(row["row"])
        for row in self._rows:
            self._stack.addArrangedSubview_(row["row"])
        self._retag()
        self._resize_stack()

    def _collect(self):
        fields = []
        for row in self._rows:
            label = str(row["label"].stringValue() or "").strip()
            idx = int(row["type"].indexOfSelectedItem())
            kind = TYPE_LABELS[max(0, min(idx, len(TYPE_LABELS) - 1))][1]
            options = [o.strip() for o in str(row["options"].stringValue() or "").split(",") if o.strip()]
            fields.append(
                {
                    "key": label,
                    "label": label,
                    "type": kind,
                    "options": options,
                    "default": options[0] if kind == "select" and options else "",
                }
            )
        return schema.normalize(fields)

    def savePressed_(self, sender):
        name = str(self._name_field.stringValue() or "").strip()
        fields = self._collect()
        if not name:
            self._status.setStringValue_("名称不能为空")
            return
        problems = schema.validate(fields)
        if problems:
            self._status.setStringValue_(problems[0])
            return
        errors = self.on_save(name, fields) if self.on_save else []
        if errors:
            self._status.setStringValue_(errors[0])
            return
        self.close()

    def cancelPressed_(self, sender):
        self.close()

"""模板/表单编辑视图：内置在聚合 input 的窗口里，不是外置窗口。

视图只发回调：on_save(name, fields)、on_close()。
存储与投递在 palette / templates；新增字段类型不需要改这里。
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

WIDTH = 380


def _flipped_view_class():
    """NSScrollView 的文档视图默认左下原点；不翻转，行会贴在底部。"""
    global _FLIPPED
    if _FLIPPED is not None:
        return _FLIPPED
    import objc
    from AppKit import NSView

    class _Flipped(NSView):
        def isFlipped(self):
            return True

    _Flipped.isFlipped = objc.selector(_Flipped.isFlipped, signature=b"B@:")
    _FLIPPED = _Flipped
    return _Flipped


_FLIPPED = None


class TemplateEditorView:
    """一块可以塞进 palette 内容视图的编辑面板。"""

    def __init__(self, on_save, on_close):
        self.on_save = on_save
        self.on_close = on_close
        self.view = None
        self._rows = []
        self._status = None
        self._name_field = None
        self._stack = None

    # ── 构建 ──────────────────────────────────────────────────

    def build(self, template: dict | None, width: int = WIDTH, height: int = 600):
        from AppKit import (
            NSButton,
            NSColor,
            NSMakeRect,
            NSScrollView,
            NSStackView,
            NSTextField,
            NSView,
        )

        container = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
        container.setWantsLayer_(True)
        layer = container.layer()
        if layer is not None:
            layer.setBackgroundColor_(
                NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    0.055, 0.06, 0.07, 1.0
                ).CGColor()
            )
        self.view = container

        title = NSTextField.labelWithString_("编辑模板")
        title.setFrame_(NSMakeRect(16, height - 42, 160, 20))
        title.setTextColor_(NSColor.secondaryLabelColor())
        container.addSubview_(title)
        close = NSButton.buttonWithTitle_target_action_("×", self, "closePressed:")
        close.setFrame_(NSMakeRect(width - 38, height - 44, 24, 24))
        close.setBordered_(False)
        container.addSubview_(close)

        self._name_field = NSTextField.alloc().initWithFrame_(
            NSMakeRect(16, height - 78, width - 32, 24)
        )
        self._name_field.setStringValue_((template or {}).get("name") or "")
        self._name_field.setPlaceholderString_("模板名称")
        container.addSubview_(self._name_field)

        scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(16, 70, width - 32, height - 160)
        )
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll_w = width - 32
        self._stack = NSStackView.alloc().initWithFrame_(
            NSMakeRect(0, 0, scroll_w, 10)
        )
        self._stack.setOrientation_(1)
        self._stack.setSpacing_(8)
        self._stack.setAlignment_(1)
        self._doc = _flipped_view_class().alloc().initWithFrame_(
            NSMakeRect(0, 0, scroll_w, 10)
        )
        self._doc.addSubview_(self._stack)
        scroll.setDocumentView_(self._doc)
        container.addSubview_(scroll)
        self._scroll_w = scroll_w

        add = NSButton.buttonWithTitle_target_action_("+ 添加字段", self, "addPressed:")
        add.setFrame_(NSMakeRect(16, 34, 110, 28))
        container.addSubview_(add)
        save = NSButton.buttonWithTitle_target_action_("保存", self, "savePressed:")
        save.setFrame_(NSMakeRect(width - 190, 34, 80, 28))
        container.addSubview_(save)
        cancel = NSButton.buttonWithTitle_target_action_("取消", self, "cancelPressed:")
        cancel.setFrame_(NSMakeRect(width - 100, 34, 80, 28))
        container.addSubview_(cancel)
        self._status = NSTextField.labelWithString_("")
        self._status.setFrame_(NSMakeRect(140, 38, width - 340, 20))
        container.addSubview_(self._status)

        for field in (template or {}).get("fields") or []:
            self._add_row(field)
        if not self._rows and template is None:
            self._add_row({"label": "账号", "type": "text"})
        return container

    def focus(self):
        if self.view is not None and self._name_field is not None:
            self.view.window().makeFirstResponder_(self._name_field)

    def close(self):
        if self.view is not None:
            self.view.removeFromSuperview()
            self.view = None
        if self.on_close:
            self.on_close()

    # ── 行 ────────────────────────────────────────────────────

    def _add_row(self, field=None):
        from AppKit import NSButton, NSMakeRect, NSPopUpButton, NSStackView, NSTextField

        field = schema.normalize_field(field or {"label": "", "type": "text"})
        row = NSStackView.alloc().initWithFrame_(NSMakeRect(0, 0, self._scroll_w, 28))
        row.setOrientation_(0)
        row.setSpacing_(6)

        label = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 92, 24))
        label.setStringValue_(field.get("label") or "")
        label.setPlaceholderString_("字段名")
        row.addArrangedSubview_(label)

        popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 78, 24), False)
        popup.addItemsWithTitles_([t for t, _ in TYPE_LABELS])
        types = [t for _, t in TYPE_LABELS]
        popup.selectItemAtIndex_(types.index(field.get("type", "text")))
        row.addArrangedSubview_(popup)

        opts = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 72, 24))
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
        self._retag()
        self._resize_stack()

    def _index_of(self, sender):
        return int(sender.tag())

    def _retag(self):
        for i, row in enumerate(self._rows):
            for key in ("up", "down", "delete"):
                row[key].setTag_(i)

    def _resize_stack(self):
        h = max(1, len(self._rows)) * 36
        self._stack.setFrameSize_((self._scroll_w, h))
        self._doc.setFrameSize_((self._scroll_w, h))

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

    def closePressed_(self, sender):
        self.close()

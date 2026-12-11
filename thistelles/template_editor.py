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
            NSAppearance,
            NSAppearanceNameDarkAqua,
            NSButton,
            NSColor,
            NSFont,
            NSMakeRect,
            NSScrollView,
            NSStackView,
            NSTextField,
            NSView,
        )

        self._bg = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.043, 0.047, 0.054, 1.0)
        self._card = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.075, 0.08, 0.09, 1.0)
        self._ink = NSColor.colorWithCalibratedWhite_alpha_(0.92, 1.0)
        self._dim = NSColor.colorWithCalibratedWhite_alpha_(0.52, 1.0)
        self._accent = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.61, 0.56, 0.94, 1.0)

        container = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
        container.setWantsLayer_(True)
        container.setAppearance_(NSAppearance.appearanceNamed_(NSAppearanceNameDarkAqua))
        layer = container.layer()
        if layer is not None:
            layer.setBackgroundColor_(self._bg.CGColor())
        self.view = container

        # 左侧分隔线：和 input 之间有一条 1px 的边界，而不是白板贴上去。
        edge = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 1, height))
        edge.setWantsLayer_(True)
        if edge.layer() is not None:
            edge.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.08).CGColor()
            )
        container.addSubview_(edge)

        title = NSTextField.labelWithString_("编辑模板")
        title.setFrame_(NSMakeRect(20, height - 40, 160, 20))
        title.setTextColor_(self._dim)
        title.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(title)
        close = NSButton.buttonWithTitle_target_action_("×", self, "closePressed:")
        close.setFrame_(NSMakeRect(width - 40, height - 42, 24, 24))
        close.setBordered_(False)
        close.setFont_(NSFont.systemFontOfSize_(16))
        close.setContentTintColor_(self._dim)
        container.addSubview_(close)

        self._name_field = NSTextField.alloc().initWithFrame_(
            NSMakeRect(20, height - 80, width - 40, 26)
        )
        self._name_field.setStringValue_((template or {}).get("name") or "")
        self._name_field.setPlaceholderString_("模板名称")
        self._name_field.setBordered_(False)
        self._name_field.setBezeled_(False)
        self._name_field.setDrawsBackground_(False)
        self._name_field.setFont_(NSFont.systemFontOfSize_(16))
        self._name_field.setTextColor_(self._ink)
        self._name_field.setBackgroundColor_(NSColor.clearColor())
        try:
            cell = self._name_field.cell()
            cell.setDrawsBackground_(False)
            cell.setBezeled_(False)
            cell.setBackgroundColor_(NSColor.clearColor())
        except Exception:
            pass
        container.addSubview_(self._name_field)
        underline = NSView.alloc().initWithFrame_(
            NSMakeRect(20, height - 84, width - 40, 1)
        )
        underline.setWantsLayer_(True)
        if underline.layer() is not None:
            underline.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.08).CGColor()
            )
        container.addSubview_(underline)

        scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(16, 70, width - 32, height - 160)
        )
        scroll.setHasVerticalScroller_(True)
        scroll.setHidden_(False)
        scroll.setDrawsBackground_(False)
        scroll.setBackgroundColor_(NSColor.clearColor())
        scroll.contentView().setDrawsBackground_(False)
        try:
            from AppKit import NSScrollerStyleOverlay
            scroll.setScrollerStyle_(NSScrollerStyleOverlay)
            scroll.setAppearance_(NSAppearance.appearanceNamed_(NSAppearanceNameDarkAqua))
        except Exception:
            pass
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
        add.setFrame_(NSMakeRect(20, 30, 110, 28))
        add.setBordered_(False)
        add.setContentTintColor_(self._accent)
        add.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(add)
        save = NSButton.buttonWithTitle_target_action_("保存", self, "savePressed:")
        save.setFrame_(NSMakeRect(width - 184, 28, 72, 32))
        save.setBordered_(False)
        save.setWantsLayer_(True)
        if save.layer() is not None:
            save.layer().setBackgroundColor_(self._accent.CGColor())
            save.layer().setCornerRadius_(8)
        save.setAttributedTitle_(
            __import__("Foundation").NSAttributedString.alloc().initWithString_attributes_(
                "保存",
                {
                    "NSFont": NSFont.systemFontOfSize_weight_(12, 0.3),
                    "NSColor": NSColor.whiteColor(),
                },
            )
        )
        container.addSubview_(save)
        cancel = NSButton.buttonWithTitle_target_action_("取消", self, "cancelPressed:")
        cancel.setFrame_(NSMakeRect(width - 104, 28, 72, 32))
        cancel.setBordered_(False)
        cancel.setContentTintColor_(self._dim)
        cancel.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(cancel)
        self._status = NSTextField.labelWithString_("")
        self._status.setFrame_(NSMakeRect(140, 34, width - 340, 18))
        self._status.setTextColor_(NSColor.systemRedColor())
        self._status.setFont_(NSFont.systemFontOfSize_(11))
        container.addSubview_(self._status)

        for field in (template or {}).get("fields") or []:
            self._add_row(field)
        if not self._rows and template is None:
            self._add_row({"label": "账号", "type": "text"})
        return container

    def focus(self):
        if self.view is None or self._name_field is None:
            return
        win = self.view.window()
        win.makeFirstResponder_(self._name_field)
        # NSTextField 的 field editor 默认画白底；即使 cell 设了透明，
        # 聚焦时仍会冒出一条白框。这里把 field editor 也清掉。
        try:
            from AppKit import NSColor

            fe = win.fieldEditor_forObject_(True, self._name_field)
            if fe is not None:
                fe.setDrawsBackground_(False)
                fe.setBackgroundColor_(NSColor.clearColor())
        except Exception:
            pass

    def close(self):
        if self.view is not None:
            self.view.removeFromSuperview()
            self.view = None
        if self.on_close:
            self.on_close()

    # ── 行 ────────────────────────────────────────────────────

    def _add_row(self, field=None):
        from AppKit import (
            NSButton,
            NSColor,
            NSFont,
            NSMakeRect,
            NSPopUpButton,
            NSStackView,
            NSTextField,
        )

        field = schema.normalize_field(field or {"label": "", "type": "text"})
        row = NSStackView.alloc().initWithFrame_(NSMakeRect(0, 0, self._scroll_w, 40))
        row.setOrientation_(0)
        row.setSpacing_(6)
        row.setWantsLayer_(True)
        if row.layer() is not None:
            row.layer().setBackgroundColor_(self._card.CGColor())
            row.layer().setCornerRadius_(8)
        try:
            from AppKit import NSEdgeInsets, NSEdgeInsetsMake
            row.setEdgeInsets_(NSEdgeInsetsMake(8, 10, 8, 10))
        except Exception:
            pass

        label = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 92, 24))
        label.setStringValue_(field.get("label") or "")
        label.setPlaceholderString_("字段名")
        label.setBordered_(False)
        label.setBezeled_(False)
        label.setDrawsBackground_(False)
        label.setFont_(NSFont.systemFontOfSize_(12))
        label.setTextColor_(self._ink)
        label.setBackgroundColor_(NSColor.clearColor())
        try:
            label.cell().setDrawsBackground_(False)
            label.cell().setBackgroundColor_(NSColor.clearColor())
        except Exception:
            pass
        row.addArrangedSubview_(label)

        popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 78, 24), False)
        popup.addItemsWithTitles_([t for t, _ in TYPE_LABELS])
        types = [t for _, t in TYPE_LABELS]
        popup.selectItemAtIndex_(types.index(field.get("type", "text")))
        popup.setBordered_(False)
        popup.setWantsLayer_(True)
        if popup.layer() is not None:
            popup.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.06).CGColor()
            )
            popup.layer().setCornerRadius_(6)
        popup.setFont_(NSFont.systemFontOfSize_(11))
        popup.setContentTintColor_(self._ink)
        row.addArrangedSubview_(popup)

        opts = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 72, 24))
        opts.setStringValue_(",".join(field.get("options") or []))
        opts.setPlaceholderString_("选项,逗号")
        opts.setBordered_(False)
        opts.setBezeled_(False)
        opts.setDrawsBackground_(False)
        opts.setFont_(NSFont.systemFontOfSize_(11))
        opts.setTextColor_(self._dim)
        opts.setBackgroundColor_(NSColor.clearColor())
        try:
            opts.cell().setDrawsBackground_(False)
            opts.cell().setBackgroundColor_(NSColor.clearColor())
        except Exception:
            pass
        row.addArrangedSubview_(opts)

        up = NSButton.buttonWithTitle_target_action_("↑", self, "moveUp:")
        up.setFrame_(NSMakeRect(0, 0, 22, 22))
        up.setBordered_(False)
        up.setContentTintColor_(self._dim)
        row.addArrangedSubview_(up)
        down = NSButton.buttonWithTitle_target_action_("↓", self, "moveDown:")
        down.setFrame_(NSMakeRect(0, 0, 22, 22))
        down.setBordered_(False)
        down.setContentTintColor_(self._dim)
        row.addArrangedSubview_(down)
        delete = NSButton.buttonWithTitle_target_action_("×", self, "deleteRow:")
        delete.setFrame_(NSMakeRect(0, 0, 22, 22))
        delete.setBordered_(False)
        delete.setContentTintColor_(self._dim)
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
        h = max(1, len(self._rows)) * 48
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

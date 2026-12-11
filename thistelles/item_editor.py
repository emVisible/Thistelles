"""文本模板 / 片段的详情编辑器：内嵌在管理列表右侧。

表单的详情在 template_editor；这里只处理「名字 + 正文」的两种对象。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class TextItemView:
    def __init__(self, kind, on_back, on_saved, on_deleted):
        self.kind = kind
        self.on_back = on_back
        self.on_saved = on_saved
        self.on_deleted = on_deleted
        self.view = None
        self._key = None

    def build(self, key=None, width=380, height=600):
        from AppKit import (
            NSAppearance,
            NSAppearanceNameDarkAqua,
            NSButton,
            NSColor,
            NSFont,
            NSMakeRect,
            NSScrollView,
            NSTextField,
            NSTextView,
            NSView,
        )

        self._bg = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.043, 0.047, 0.054, 1.0)
        self._ink = NSColor.colorWithCalibratedWhite_alpha_(0.92, 1.0)
        self._dim = NSColor.colorWithCalibratedWhite_alpha_(0.52, 1.0)
        self._accent = NSColor.colorWithCalibratedRed_green_blue_alpha_(0.61, 0.56, 0.94, 1.0)

        data = {}
        if key:
            if self.kind == "snippet":
                from . import snippets

                body = snippets.all_snippets().get(key)
                data = {"name": key, "body": body or ""}
            else:
                from . import templates as tpl

                data = tpl.get_template(key) or {}
        self._key = key

        container = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
        container.setAppearance_(NSAppearance.appearanceNamed_(NSAppearanceNameDarkAqua))
        container.setWantsLayer_(True)
        if container.layer() is not None:
            container.layer().setBackgroundColor_(self._bg.CGColor())
        self.view = container

        back = NSButton.buttonWithTitle_target_action_("‹ 返回", self, "backPressed:")
        back.setFrame_(NSMakeRect(14, height - 40, 70, 24))
        back.setBordered_(False)
        back.setContentTintColor_(self._dim)
        back.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(back)

        heading = "片段" if self.kind == "snippet" else "文本模板"
        title = NSTextField.labelWithString_(heading)
        title.setFrame_(NSMakeRect(92, height - 38, 180, 18))
        title.setTextColor_(self._dim)
        title.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(title)

        name = NSTextField.alloc().initWithFrame_(NSMakeRect(20, height - 80, width - 40, 26))
        name.setStringValue_(data.get("name") or "")
        name.setPlaceholderString_("触发记号" if self.kind == "snippet" else "模板名称")
        name.setBordered_(False)
        name.setBezeled_(False)
        name.setDrawsBackground_(False)
        name.setBackgroundColor_(NSColor.clearColor())
        name.setFont_(NSFont.systemFontOfSize_(16))
        name.setTextColor_(self._ink)
        try:
            name.cell().setDrawsBackground_(False)
            name.cell().setBackgroundColor_(NSColor.clearColor())
        except Exception:
            pass
        container.addSubview_(name)
        self._name = name

        underline = NSView.alloc().initWithFrame_(NSMakeRect(20, height - 84, width - 40, 1))
        underline.setWantsLayer_(True)
        if underline.layer() is not None:
            underline.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.08).CGColor()
            )
        container.addSubview_(underline)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(16, 74, width - 32, height - 170))
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll.setBackgroundColor_(NSColor.clearColor())
        scroll.contentView().setDrawsBackground_(False)
        body = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, width - 32, height - 170))
        body.setString_(data.get("body") or "")
        body.setFont_(NSFont.systemFontOfSize_(13))
        body.setTextColor_(self._ink)
        body.setBackgroundColor_(NSColor.clearColor())
        body.setDrawsBackground_(False)
        body.setRichText_(False)
        scroll.setDocumentView_(body)
        container.addSubview_(scroll)
        self._body = body

        delete = NSButton.buttonWithTitle_target_action_("删除", self, "deletePressed:")
        delete.setFrame_(NSMakeRect(20, 30, 70, 28))
        delete.setBordered_(False)
        delete.setContentTintColor_(NSColor.systemRedColor())
        delete.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(delete)
        save = NSButton.buttonWithTitle_target_action_("保存", self, "savePressed:")
        save.setFrame_(NSMakeRect(width - 104, 28, 84, 32))
        save.setBordered_(False)
        save.setWantsLayer_(True)
        if save.layer() is not None:
            save.layer().setBackgroundColor_(self._accent.CGColor())
            save.layer().setCornerRadius_(8)
        from Foundation import NSAttributedString

        save.setAttributedTitle_(
            NSAttributedString.alloc().initWithString_attributes_(
                "保存",
                {
                    "NSFont": NSFont.systemFontOfSize_weight_(12, 0.3),
                    "NSColor": NSColor.whiteColor(),
                },
            )
        )
        container.addSubview_(save)
        return container

    def focus(self):
        if self.view is not None:
            self.view.window().makeFirstResponder_(self._name)

    def backPressed_(self, sender):
        self.on_back()

    def savePressed_(self, sender):
        name = str(self._name.stringValue() or "").strip()
        body = str(self._body.string() or "")
        if not name or not body.strip():
            return
        if self.kind == "snippet":
            from . import snippets

            normalized = snippets.normalize_token(name)
            if not normalized:
                return
            if self._key and self._key != normalized:
                snippets.delete_snippet(self._key)
            snippets.save_snippet(normalized, body)
        else:
            from . import templates as tpl

            tpl.save_template(name, body)
        self.on_saved()

    def deletePressed_(self, sender):
        if not self._key:
            return
        if self.kind == "snippet":
            from . import snippets

            snippets.delete_snippet(self._key)
        else:
            from . import templates as tpl

            tpl.delete_template(self._key)
        self.on_deleted()

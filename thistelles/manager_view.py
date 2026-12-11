"""模板与片段的管理列表：嵌在聚合 input 右侧的查看/增删入口。

列表只负责「有哪些、选哪个、删哪个」；具体编辑仍交给现有编辑器：
表单用侧面板的字段编辑，文本模板/片段用各自的窗口。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class ManagerView:
    def __init__(self, on_open, on_new, on_delete, on_close):
        self.on_open = on_open
        self.on_new = on_new
        self.on_delete = on_delete
        self.on_close = on_close
        self.view = None
        self.kind = "template"
        self._stack = None
        self._rows = []
        self._selected = None
        self._tabs = None

    def build(self, width=380, height=600):
        from AppKit import (
            NSAppearance,
            NSAppearanceNameDarkAqua,
            NSButton,
            NSColor,
            NSFont,
            NSMakeRect,
            NSScrollView,
            NSSegmentedControl,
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
        if container.layer() is not None:
            container.layer().setBackgroundColor_(self._bg.CGColor())
        self.view = container

        edge = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 1, height))
        edge.setWantsLayer_(True)
        if edge.layer() is not None:
            edge.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.08).CGColor()
            )
        container.addSubview_(edge)

        title = NSTextField.labelWithString_("管理")
        title.setFrame_(NSMakeRect(20, height - 40, 120, 20))
        title.setTextColor_(self._dim)
        title.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(title)
        close = NSButton.buttonWithTitle_target_action_("×", self, "closePressed:")
        close.setFrame_(NSMakeRect(width - 40, height - 42, 24, 24))
        close.setBordered_(False)
        close.setContentTintColor_(self._dim)
        container.addSubview_(close)

        self._tabs = NSSegmentedControl.alloc().initWithFrame_(NSMakeRect(20, height - 78, 180, 26))
        self._tabs.setSegmentCount_(2)
        self._tabs.setLabel_forSegment_("模板", 0)
        self._tabs.setLabel_forSegment_("片段", 1)
        self._tabs.setSelectedSegment_(0)
        self._tabs.setTarget_(self)
        self._tabs.setAction_("tabChanged:")
        container.addSubview_(self._tabs)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(16, 74, width - 32, height - 170))
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll.setBackgroundColor_(NSColor.clearColor())
        scroll.contentView().setDrawsBackground_(False)
        self._stack = NSStackView.alloc().initWithFrame_(NSMakeRect(0, 0, width - 32, 10))
        self._stack.setOrientation_(1)
        self._stack.setSpacing_(8)
        self._stack.setAlignment_(1)
        from .template_editor import _flipped_view_class

        self._doc = _flipped_view_class().alloc().initWithFrame_(
            NSMakeRect(0, 0, width - 32, 10)
        )
        self._doc.addSubview_(self._stack)
        scroll.setDocumentView_(self._doc)
        self._scroll_w = width - 32
        container.addSubview_(scroll)

        add = NSButton.buttonWithTitle_target_action_("+ 新建", self, "newPressed:")
        add.setFrame_(NSMakeRect(20, 30, 90, 28))
        add.setBordered_(False)
        add.setContentTintColor_(self._accent)
        add.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(add)
        delete = NSButton.buttonWithTitle_target_action_("删除", self, "deletePressed:")
        delete.setFrame_(NSMakeRect(width - 100, 30, 80, 28))
        delete.setBordered_(False)
        delete.setContentTintColor_(NSColor.systemRedColor())
        delete.setFont_(NSFont.systemFontOfSize_(12))
        container.addSubview_(delete)

        self.refresh()
        return container

    def _flipped(self):
        return self._doc

    def refresh(self):
        if self._stack is None:
            return
        for row in self._rows:
            self._stack.removeArrangedSubview_(row)
            row.removeFromSuperview()
        self._rows = []
        self._keys = []
        self._selected = None

        from . import snippets, templates as tpl

        items = []
        if self.kind == "template":
            for t in tpl.all_templates():
                badge = "表单" if t.get("fields") else "文本"
                items.append((t["name"], f"{t['name']}   ·  {badge}"))
        else:
            for token in sorted(snippets.all_snippets()):
                items.append((token, token))

        from AppKit import NSButton, NSColor, NSFont, NSMakeRect

        for key, label in items:
            button = NSButton.buttonWithTitle_target_action_(label, self, "rowPressed:")
            button.setFrame_(NSMakeRect(0, 0, self._scroll_w, 36))
            button.setBordered_(False)
            button.setAlignment_(0)
            button.setFont_(NSFont.systemFontOfSize_(12))
            button.setContentTintColor_(self._ink)
            button.setTag_(len(self._keys))
            button.setWantsLayer_(True)
            if button.layer() is not None:
                button.layer().setBackgroundColor_(self._card.CGColor())
                button.layer().setCornerRadius_(8)
            self._stack.addArrangedSubview_(button)
            self._rows.append(button)
            self._keys.append(key)

        h = max(1, len(self._rows)) * 44
        self._stack.setFrameSize_((self._scroll_w, h))
        self._doc.setFrameSize_((self._scroll_w, h))

    def tabChanged_(self, sender):
        self.kind = "snippet" if int(sender.selectedSegment()) == 1 else "template"
        self.refresh()

    def rowPressed_(self, sender):
        i = int(sender.tag())
        if not (0 <= i < len(self._keys)):
            return
        key = self._keys[i]
        self._selected = key
        self.on_open(self.kind, key)

    def newPressed_(self, sender):
        if self.kind != "template":
            self.on_new(self.kind, self.kind)
            return
        from AppKit import NSMenu, NSMenuItem

        menu = NSMenu.alloc().init()
        for title, sub in (("新建表单", "form"), ("新建文本模板", "text")):
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                title, "newTemplateKind:", ""
            )
            item.setTarget_(self)
            item.setRepresentedObject_(sub)
            menu.addItem_(item)
        menu.popUpMenuPositioningItem_atLocation_inView_(
            None, (0, 0), sender
        )

    def newTemplateKind_(self, sender):
        self.on_new("template", sender.representedObject())

    def deletePressed_(self, sender):
        if self._selected:
            self.on_delete(self.kind, self._selected)
            self.refresh()

    def closePressed_(self, sender):
        self.on_close()

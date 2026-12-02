"""片段窗口：在软件里添加、修改、删除片段，存进本机 sqlite（snippets.db）。

只做控件 ↔ snippets 的桥接；存储规则（规范化、校验）都在 snippets 模块里。
保存后不用重启——面板每次按空格都重新读库。
"""

import logging

import objc
from AppKit import (
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSFloatingWindowLevel,
    NSFont,
    NSMakeRect,
    NSRunningApplication,
    NSScrollView,
    NSTableColumn,
    NSTableView,
    NSTextField,
    NSTextView,
    NSView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskTitled,
)
from Foundation import NSIndexSet, NSObject, NSMakePoint

from . import app_icon
from . import snippets

try:
    from AppKit import NSApplicationActivateIgnoringOtherApps
except ImportError:  # 旧系统兜底
    NSApplicationActivateIgnoringOtherApps = 1 << 1

logger = logging.getLogger(__name__)

WINDOW_SIZE = (480, 460)


def _label(text):
    tf = NSTextField.labelWithString_(text)
    f = tf.frame()
    tf.setFrame_(((0, 0), (112, f.size.height)))
    return tf


def _new_button(title, x, y, width):
    b = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, width, 28))
    b.setTitle_(title)
    b.setBezelStyle_(1)  # rounded
    return b


class SnippetsPanel(NSObject):
    """片段窗口控制器：持有窗口与控件引用。"""

    def initWithApp_(self, app):
        self = objc.super(SnippetsPanel, self).init()
        if not self:
            return None
        self.app = app
        self.window = None
        self.table = None
        self.tokenField = None
        self.bodyView = None
        self.statusLabel = None
        self.hintLabel = None
        self._tokens: list[str] = []
        self._policy_promoted = False
        return self

    # ── 对外入口 ─────────────────────────────────────────────────

    def show(self):
        self._promote_policy()
        self._activate_app()
        if self.window is not None:
            self.window.makeKeyAndOrderFront_(None)
            self._reload_rows()
            return
        win = self._build_window()
        win.setReleasedWhenClosed_(False)
        win.setLevel_(NSFloatingWindowLevel)
        win.setDelegate_(self)
        win.center()
        self.window = win
        self._reload_rows()
        win.makeKeyAndOrderFront_(None)

    def windowWillClose_(self, notification):
        self.window = None
        self._demote_policy()

    def _promote_policy(self):
        try:
            self._policy_promoted = app_icon.promote_to_regular()
        except Exception:
            logger.debug("snippets: policy promote failed", exc_info=True)

    def _demote_policy(self):
        if not self._policy_promoted:
            return
        self._policy_promoted = False
        try:
            NSApplication.sharedApplication().setActivationPolicy_(
                NSApplicationActivationPolicyAccessory
            )
        except Exception:
            logger.debug("snippets: policy demote failed", exc_info=True)

    def _activate_app(self):
        try:
            NSRunningApplication.currentApplication().activateWithOptions_(
                NSApplicationActivateIgnoringOtherApps
            )
        except Exception:
            try:
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass

    # ── 布局 ─────────────────────────────────────────────────────

    def _build_window(self):
        w, h = WINDOW_SIZE
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((120, 120), (w, h)),
            NSWindowStyleMaskTitled
            | NSWindowStyleMaskClosable
            | NSWindowStyleMaskMiniaturizable,
            NSBackingStoreBuffered,
            False,
        )
        win.setTitle_(self.app._tr("snippets_title"))
        win.setBackgroundColor_(NSColor.windowBackgroundColor())

        content = NSView.alloc().initWithFrame_(((0, 0), (w, h)))
        win.setContentView_(content)

        pad = 20
        hint_h = 34
        hint_y = h - pad - hint_h
        self.hintLabel = NSTextField.labelWithString_(self.app._tr("snippets_hint"))
        self.hintLabel.setFrame_(NSMakeRect(pad, hint_y, w - pad * 2, hint_h))
        self.hintLabel.setFont_(NSFont.systemFontOfSize_(12))
        self.hintLabel.setTextColor_(NSColor.secondaryLabelColor())
        self.hintLabel.setLineBreakMode_(0)
        try:
            self.hintLabel.cell().setWraps_(True)
        except Exception:
            pass
        content.addSubview_(self.hintLabel)

        top = hint_y - 12

        # 左侧：已有片段列表
        list_w = 170
        list_h = top - 64
        scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(pad, 64, list_w, list_h)
        )
        scroll.setBorderType_(1)
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)

        table = NSTableView.alloc().initWithFrame_(((0, 0), (list_w, list_h)))
        column = NSTableColumn.alloc().initWithIdentifier_("token")
        column.setWidth_(list_w - 20)
        table.addTableColumn_(column)
        table.setHeaderView_(None)
        table.setAllowsMultipleSelection_(False)
        table.setDataSource_(self)
        table.setDelegate_(self)
        table.setRowHeight_(24)
        scroll.setDocumentView_(table)
        content.addSubview_(scroll)
        self.table = table

        # 右侧：记号 + 多行正文
        right_x = pad + list_w + 16
        right_w = w - right_x - pad

        token_label = _label(self.app._tr("snippets_token_label"))
        token_label.setFrameOrigin_(NSMakePoint(right_x, top - 20))
        content.addSubview_(token_label)

        self.tokenField = NSTextField.textFieldWithString_("")
        self.tokenField.setFrame_(NSMakeRect(right_x, top - 48, right_w, 26))
        self.tokenField.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(13, 0.0))
        content.addSubview_(self.tokenField)

        body_label = _label(self.app._tr("snippets_body_label"))
        body_label.setFrameOrigin_(NSMakePoint(right_x, top - 78))
        content.addSubview_(body_label)

        body_h = top - 150
        body_scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(right_x, 64, right_w, body_h)
        )
        body_scroll.setBorderType_(1)
        body_scroll.setHasVerticalScroller_(True)
        body_scroll.setAutohidesScrollers_(True)

        body = NSTextView.alloc().initWithFrame_(((0, 0), (right_w, body_h)))
        body.setRichText_(False)
        body.setImportsGraphics_(False)
        body.setAllowsUndo_(True)
        body.setVerticallyResizable_(True)
        body.setHorizontallyResizable_(False)
        body.setAutoresizingMask_(2)
        body.setMinSize_((0, body_h))
        body.setMaxSize_((1.0e7, 1.0e7))
        body.setTextContainerInset_((4, 6))
        body.setFont_(NSFont.systemFontOfSize_(13))
        container = body.textContainer()
        if container is not None:
            container.setWidthTracksTextView_(True)
            container.setContainerSize_((right_w, 1.0e7))
        body_scroll.setDocumentView_(body)
        content.addSubview_(body_scroll)
        self.bodyView = body

        # 按钮行
        self.statusLabel = NSTextField.labelWithString_("")
        self.statusLabel.setFrame_(NSMakeRect(pad, 22, 200, 18))
        self.statusLabel.setFont_(NSFont.systemFontOfSize_(12))
        self.statusLabel.setTextColor_(NSColor.secondaryLabelColor())
        content.addSubview_(self.statusLabel)

        btn_y = 18
        new_btn = _new_button(self.app._tr("snippets_new"), w - pad - 300, btn_y, 90)
        new_btn.setAction_("newPressed:")
        delete_btn = _new_button(self.app._tr("snippets_delete"), w - pad - 200, btn_y, 90)
        delete_btn.setAction_("deletePressed:")
        save_btn = _new_button(self.app._tr("snippets_save"), w - pad - 100, btn_y, 90)
        save_btn.setAction_("savePressed:")
        for b in (new_btn, delete_btn, save_btn):
            b.setTarget_(self)
            content.addSubview_(b)

        return win

    # ── 数据 ─────────────────────────────────────────────────────

    def _reload_rows(self):
        table = snippets.all_snippets()
        self._tokens = sorted(table)
        if self.table is not None:
            self.table.reloadData()

    def numberOfRowsInTableView_(self, table):
        return len(self._tokens)

    def tableView_objectValueForTableColumn_row_(self, table, column, row):
        if not (0 <= row < len(self._tokens)):
            return None
        return self._tokens[row]

    def tableViewSelectionDidChange_(self, notification):
        row = self.table.selectedRow() if self.table is not None else -1
        if not (0 <= row < len(self._tokens)):
            return
        token = self._tokens[row]
        table = snippets.all_snippets()
        self.tokenField.setStringValue_(token)
        self.bodyView.setString_(table.get(token, ""))
        self._set_status("")

    def _selected_token(self):
        row = self.table.selectedRow() if self.table is not None else -1
        if 0 <= row < len(self._tokens):
            return self._tokens[row]
        return None

    def _set_status(self, text):
        if self.statusLabel is not None:
            self.statusLabel.setStringValue_(text or "")

    # ── 动作 ─────────────────────────────────────────────────────

    def newPressed_(self, sender):
        if self.table is not None:
            self.table.deselectAll_(None)
        self.tokenField.setStringValue_("")
        self.bodyView.setString_("")
        self._set_status("")
        self.window.makeFirstResponder_(self.tokenField)

    def savePressed_(self, sender):
        # 字段编辑器还没提交时 stringValue 拿到的是旧值/空串：先结束编辑再读。
        if self.window is not None:
            self.window.endEditingFor_(None)
        token = self.tokenField.stringValue()
        body = str(self.bodyView.string() or "")
        normalized = snippets.normalize_token(token)
        if normalized is None:
            self._set_status(self.app._tr("snippets_invalid_token"))
            return
        if not body.strip():
            self._set_status(self.app._tr("snippets_invalid_body"))
            return
        if snippets.save_snippet(normalized, body):
            self._reload_rows()
            self._select_token(normalized)
            self._set_status(self.app._tr("snippets_saved"))
        else:
            self._set_status(self.app._tr("snippets_invalid_token"))

    def deletePressed_(self, sender):
        if self.window is not None:
            self.window.endEditingFor_(None)
        token = self._selected_token() or snippets.normalize_token(
            self.tokenField.stringValue()
        )
        if token and snippets.delete_snippet(token):
            self.tokenField.setStringValue_("")
            self.bodyView.setString_("")
            self._reload_rows()
            self._set_status(self.app._tr("snippets_deleted"))
        else:
            self._set_status(self.app._tr("snippets_invalid_token"))

    def _select_token(self, token):
        if self.table is None or not token:
            return
        try:
            idx = self._tokens.index(token)
        except ValueError:
            return
        self.table.selectRowIndexes_byExtendingSelection_(
            NSIndexSet.indexSetWithIndex_(idx), False
        )


def show_snippets(app) -> SnippetsPanel:
    """对外入口：创建或聚焦片段窗口。"""
    panel = getattr(app, "_snippets_panel", None)
    if panel is None:
        panel = SnippetsPanel.alloc().initWithApp_(app)
        app._snippets_panel = panel
    panel.show()
    return panel

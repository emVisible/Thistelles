"""模板编辑窗口。

复用片段窗口的骨架（表格选一条 + 名字 + 正文 + 保存/删除），只换数据源。
不另写一套布局，因为两件事的编辑形态本来就一样——差别只在数据层与提示文案。

模板比片段多一条硬约束：**正文里的骨架不可删**。那一层在编辑面板里不做，
因为编辑器是「改模板」，本来就该能改；骨架约束只在**使用模板时**生效。
"""

from __future__ import annotations

import logging

import objc
from AppKit import NSMakeRect

from . import snippets_window
from . import templates as tpl

logger = logging.getLogger(__name__)


class TemplatesPanel(snippets_window.SnippetsPanel):
    """把片段窗口的数据源换成模板。"""

    def _reload_rows(self):
        # 表单的字段与类型在 ⌘E 侧面板编辑；旧窗口只留文本模板。
        table = [t for t in tpl.all_templates() if not t.get("fields")]
        self._tokens = [t["name"] for t in table]
        if self.table is not None:
            self.table.reloadData()

    def tableViewSelectionDidChange_(self, notification):
        row = self.table.selectedRow() if self.table is not None else -1
        if not (0 <= row < len(self._tokens)):
            return
        name = self._tokens[row]
        data = tpl.get_template(name)
        if data is None:
            return
        self.tokenField.setStringValue_(name)
        self.bodyView.setString_(data["body"])
        self._set_status(
            "表单：密码行写 {{secret}}；保存后菜单里会出现 [表单] 标记"
            if data.get("fields")
            else ""
        )

    def _selected_token(self):
        row = self.table.selectedRow() if self.table is not None else -1
        if 0 <= row < len(self._tokens):
            return self._tokens[row]
        return None

    def savePressed_(self, sender):
        if self.window is not None:
            self.window.endEditingFor_(None)
        name = self.tokenField.stringValue().strip()
        body = str(self.bodyView.string() or "")
        if not name:
            self._set_status(self.app._tr("templates_invalid_name"))
            return
        if not body.strip():
            self._set_status(self.app._tr("templates_invalid_body"))
            return
        if tpl.save_template(name, body):
            self._reload_rows()
            self._select_token(name)
            self._set_status(self.app._tr("templates_saved"))
        else:
            self._set_status(self.app._tr("templates_invalid_name"))

    def deletePressed_(self, sender):
        if self.window is not None:
            self.window.endEditingFor_(None)
        name = self._selected_token() or self.tokenField.stringValue().strip()
        if name and tpl.delete_template(name):
            self.tokenField.setStringValue_("")
            self.bodyView.setString_("")
            self._reload_rows()
            self._set_status(self.app._tr("templates_deleted"))
        else:
            self._set_status(self.app._tr("templates_invalid_name"))

    def _build_window(self):
        win = objc.super(TemplatesPanel, self)._build_window()
        win.setTitle_(self.app._tr("templates_title"))
        if self.hintLabel is not None:
            self.hintLabel.setStringValue_(self.app._tr("templates_hint"))
        return win


def show_templates(app) -> TemplatesPanel:
    panel = TemplatesPanel.alloc().initWithApp_(app)
    panel.show()
    return panel

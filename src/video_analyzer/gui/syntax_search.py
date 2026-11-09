"""Cancellable current-frame search, sharing the window's request ownership."""
from PySide6.QtGui import QAction,QKeySequence
from PySide6.QtCore import Qt

from video_analyzer.core.syntax_search import search_syntax
from video_analyzer.gui.workers import Worker
from video_analyzer.models.cache import LruCache


class SyntaxSearchMixin:
    def _build_syntax_search(self, menu):
        self._syntax_search_cache=LruCache(max_items=8)
        self.syntax.search_invalidated.connect(lambda:self._invalidate('syntax_search'))
        self.syntax.search_requested.connect(self._search_current_syntax)
        self.syntax.full_analysis_requested.connect(self._prepare_feature_index)
        self.act_syntax_search=QAction('查找当前帧语法…',self)
        self.act_syntax_search.setShortcut(QKeySequence('Ctrl+F'))
        self.act_syntax_search.triggered.connect(self._focus_syntax_search)
        menu.addAction(self.act_syntax_search)
        for text,shortcut,direction in (('下一语法匹配','F3',1),('上一语法匹配','Shift+F3',-1)):
            action=menu.addAction(text)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(lambda checked=False,d=direction:self._next_syntax_match(d))

    def _focus_syntax_search(self):
        self.playback.pause()
        if self.act_focus.isChecked():
            self.act_focus.setChecked(False)
        self.syntax_dock.show()
        self.syntax_dock.raise_()
        self.syntax.tabs.setCurrentWidget(self.syntax.tree)
        self.syntax.search.setFocus()
        self.syntax.search.selectAll()

    def _next_syntax_match(self,direction):
        self._focus_syntax_search()
        self.syntax.find_next(direction)

    def _reveal_syntax_bytes(self):
        hidden=self.hex_dock.isHidden()
        if not self.hex_dock.isFloating() and self.tabifiedDockWidgets(self.hex_dock):
            # Hidden reference/statistics tabs can impose their minimum height
            # on this byte pane and force a small main window to grow.
            self.removeDockWidget(self.hex_dock)
            self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea,self.hex_dock)
        self.hex_dock.show()
        self.hex_dock.raise_()
        if hidden and not self.hex_dock.isFloating():
            self.resizeDocks([self.hex_dock],[max(160,min(220,self.height()//4))],Qt.Orientation.Vertical)

    def _syntax_playback_changed(self):
        if hasattr(self,'_syntax_search_cache'):
            self.syntax.search_suspended=self.playback.state.playing
            if self.syntax.search.text().strip():
                self.syntax._schedule_search()

    def _syntax_query_key(self,query):
        return self.syntax.model_generation,self.syntax.scope_token,tuple(query.casefold().split())

    def _search_current_syntax(self,query):
        if query!=self.syntax.search.text() or not query.strip() or not self.syntax.scope_nals:
            return
        if self.playback.state.playing:
            self.syntax.clear_search('播放中暂停语法搜索；暂停后搜索当前帧')
            return
        key=self._syntax_query_key(query)
        cached=self._syntax_search_cache.get(key)
        if cached is not None:
            self.syntax.show_search_result(cached)
            return
        nals=self.syntax.scope_nals
        def ready(result):
            if key==self._syntax_query_key(self.syntax.search.text()):
                self._syntax_search_cache.put(key,result)
                self.syntax.show_search_result(result)
        self._submit(Worker(search_syntax,nals,query),'syntax_search',ready,
            failed=lambda message:self.syntax.clear_search(f'搜索未完成：{message}'),
            cancelled=lambda:self.syntax.clear_search('语法搜索已取消；按 Enter 重新搜索'))

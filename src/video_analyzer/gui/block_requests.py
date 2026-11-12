"""Share a frame's expensive block extraction across canvas consumers."""
from video_analyzer.gui.workers import Worker


class BlockRequestsMixin:
    def _reset_block_requests(self):
        self._block_load_target = None
        self._block_waiters = {}
        self._block_snapshot_target = None
        self._block_snapshot = None

    def _load_current_blocks(self, consumer, ready, *, failure=None):
        session = self.session
        trace = getattr(self, '_active_frame_trace', None)
        number = self.state.current_frame
        chroma = self.state.show_chroma_tree
        target = (id(session), id(session.index), number, chroma)
        if getattr(self, '_block_snapshot_target', None) == target:
            if trace is not None:trace.mark('blocks.snapshot_cache_hit')
            ready(self._block_snapshot)
            return
        if getattr(self, '_block_load_target', None) == target:
            # The session cache may already be filled while the finished signal
            # is still queued. Replace the waiter before considering that cache.
            self._block_waiters[consumer] = (ready,failure)
            return
        cached = None if chroma else session.cached_blocks(number)
        if cached is not None:
            self._block_snapshot_target, self._block_snapshot = target, cached
            if trace is not None:trace.mark('blocks.session_cache_hit')
            ready(cached)
            return
        self._invalidate('blocks')
        self._block_load_target = target
        self._block_waiters = {consumer: (ready,failure)}
        self._set_busy(True, f'正在提取帧 {number} 的块数据，可取消…')

        def fetch(*, cancel=None):
            result = (session.chroma_blocks(number, cancel=cancel) if chroma
                      else session.blocks(number, cancel=cancel))
            if trace is not None and not chroma:
                trace.detail('native_blocks', getattr(session, '_last_block_profile', {}))
            return result

        def finished(blocks):
            self._block_snapshot_target, self._block_snapshot = target, blocks
            self._block_load_target = None
            callbacks, self._block_waiters = self._block_waiters, {}
            self._set_busy(False)
            for callback,_ in callbacks.values():
                callback(blocks)

        def failed(message):
            callbacks=self._block_waiters
            self._reset_block_requests()
            self.blocks_panel.show_block(None, reason_zh=message)
            self.legend_panel.clear(message)
            self._on_task_failed(message)
            for _,failure in callbacks.values():
                if failure is not None:failure(message)

        def cancelled():
            callbacks=self._block_waiters
            self._reset_block_requests()
            self.legend_panel.clear('块数据提取已取消，可重新选择分析图层重试')
            self._on_task_cancelled()
            for _,failure in callbacks.values():
                if failure is not None:failure('块数据提取已取消，可重试')

        self._submit(Worker(fetch), 'blocks', finished, failed=failed, cancelled=cancelled)

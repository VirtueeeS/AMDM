from pathlib import Path
import unittest

JS = Path('/opt/amd-dashboard/static/app.js').read_text()
CSS = Path('/opt/amd-dashboard/static/style.css').read_text()

class CurrentTasksFrontendTest(unittest.TestCase):
    def test_home_current_tasks_uses_grouped_task_view(self):
        self.assertIn('function activeTaskGroups', JS)
        self.assertIn('const activeGroups = activeTaskGroups()', JS)
        self.assertIn("renderTaskListWithMotion('#activeTasks', activeGroups", JS)
        self.assertIn("activeGroups.length", JS)
        self.assertIn("个活跃任务", JS)
        self.assertNotIn("const active = DATA?.business?.tasks?.active || [];\n  $('#activeTasks')", JS)

    def test_status_refresh_updates_current_task_count_card(self):
        marker = "function renderStatusOnly() {"
        start = JS.index(marker)
        end = JS.index("}\n\nfunction mergeLive", start)
        body = JS[start:end]
        self.assertIn('renderOverviewCards();', body)

    def test_grouped_qobuz_task_title_has_source_url_fallback(self):
        self.assertIn('function qobuzNameFromUrl', JS)
        self.assertIn('qobuzNameFromUrl(latest.source_url)', JS)
        self.assertIn('source_url', JS)

    def test_overview_current_task_layout_keeps_title_visible(self):
        self.assertIn('.overview-tasks .task', CSS)
        self.assertIn('.overview-tasks .badges', CSS)

    def test_task_monitor_refresh_is_shorter(self):
        self.assertIn('const STATUS_REFRESH_MS = 4000;', JS)

    def test_task_list_changes_use_opacity_transform_animation(self):
        self.assertIn('function renderTaskListWithMotion', JS)
        self.assertIn("renderTaskListWithMotion('#activeTasks'", JS)
        self.assertIn('data-task-key', JS)
        self.assertIn('@keyframes taskEnter', CSS)
        self.assertIn('@keyframes taskExit', CSS)
        self.assertIn('animation:taskEnter', CSS)
        self.assertIn('animation:taskExit', CSS)
        self.assertIn('transform:', CSS)
        self.assertIn('opacity:', CSS)

    def test_task_item_hides_progress_bar_for_terminal_status(self):
        self.assertIn("const terminal = ['uploaded','completed','done','success','failed','error','cached'].includes((t.status || '').toLowerCase());", JS)
        self.assertIn("const progressPercent = !terminal && Number.isFinite(rawProgress) && rawProgress > 0", JS)

    def test_download_album_view_keeps_library_source_distinct(self):
        self.assertIn("if (hay.includes('文件库') || hay.includes('library_scan')) return 'library';", JS)
        self.assertIn("if (source.includes('文件库') || type === 'library_scan') return 'library';", JS)
        self.assertIn("if (source === 'library') return '文件库';", JS)
        self.assertIn("source === 'library'", JS)
        self.assertIn("return '文件库';", JS)

    def test_download_album_view_does_not_fallback_by_album_name_only(self):
        self.assertIn("function fileMetaForItem(exactMeta, item)", JS)
        self.assertNotIn("const albumMeta = new Map();", JS)
        self.assertNotIn("albumMeta.get(`${a.album || ''}`.toLowerCase())", JS)

    def test_initial_status_load_uses_nonblocking_cached_path(self):
        self.assertIn('loadStatus(false).then(() => {', JS)
        self.assertNotIn('loadStatus(true).then(() => {', JS)

    def test_scheduler_has_fetch_timeouts_and_self_recovery(self):
        self.assertIn('function fetchJsonWithTimeout', JS)
        self.assertIn('AbortController', JS)
        self.assertIn('function finishSchedulerTick', JS)
        self.assertIn('try {', JS[JS.index('async function scheduler()'):JS.index('function route()', JS.index('async function scheduler()'))])
        self.assertIn('finally {', JS[JS.index('async function scheduler()'):JS.index('function route()', JS.index('async function scheduler()'))])
        self.assertIn('scheduleNext(nextSchedulerDelay())', JS)
        self.assertIn("window.addEventListener('focus'", JS)
        self.assertIn("document.addEventListener('visibilitychange'", JS)

if __name__ == '__main__':
    unittest.main()

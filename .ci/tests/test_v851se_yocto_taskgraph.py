"""Fast, fully offline verifier fixtures for the actual ISSUE-87 task graph."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('taskgraph', ROOT / '.ci/check-v851se-yocto-taskgraph.py')
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def graph(tasks):
    return '\n'.join(f'NOTE: Running task {i} of {len(tasks)} (/safe/{recipe}.bb:{task})'
                     for i, (recipe, task) in enumerate(tasks, 1)) + f'\nNOTE: Tasks Summary: Attempted {len(tasks)} tasks of which 0 didn\'t need to be rerun and all succeeded.'


class TaskGraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'stamps').mkdir()
        (self.root / 'sstate').mkdir()
        self.target = [('catplay-g-iphone_git', 'do_compile'),
                       ('catplay-g-iphone_git', 'do_install'),
                       ('catplay-g-iphone_git', 'do_package')]

    def test_no_duplicate_builds_is_ready_as_source_only_proposal(self):
        report = MOD.analyze(graph(self.target), self.root/'stamps', self.root/'sstate')
        self.assertTrue(report['safe_to_execute_without_rebuild'])
        self.assertFalse(report['true_yocto_package_pass'])

    def test_duplicate_gcc_and_kernel_are_blocked_even_with_peer_sigdata(self):
        stamps = self.root/'stamps'/'linux-sunxi'
        stamps.mkdir()
        (stamps/'7.2.13.do_compile.sigdata.abcdef').touch()
        data = self.target + [('gcc-cross_15.3', 'do_compile'),
                              ('linux-sunxi_git', 'do_compile_kernelmodules')]
        report = MOD.analyze(graph(data), self.root/'stamps', self.root/'sstate')
        self.assertFalse(report['safe_to_execute_without_rebuild'])
        self.assertEqual(len(report['dangerous_rebuild_tasks']), 2)
        self.assertEqual(report['peer_kernel_compile_sigdata_hashes'], ['abcdef'])

    def test_incomplete_and_duplicate_task_indices_are_rejected(self):
        with self.assertRaises(ValueError):
            MOD.analyze(graph(self.target).replace('task 2 of', 'task 1 of'), self.root/'stamps', self.root/'sstate')
        complete = graph(self.target + [('quilt-native_0.69', 'do_fetch')])
        result = MOD.analyze(complete.replace('NOTE: Running task 4 of 4', 'NOT PRESENT'), self.root/'stamps', self.root/'sstate')
        self.assertFalse(result['safe_to_execute_without_rebuild'])
        self.assertEqual(result['unlisted_task_count'], 1)
        self.assertEqual(result['unexplained_task_count'], 1)

    def test_noexec_and_already_current_tasks_are_accounted_not_unknown(self):
        additional = [('quilt-native_0.69', 'do_fetch'), ('gnu-config_git', 'do_compile')]
        text = graph(self.target + additional).replace(
            'NOTE: Running task 5 of 5', 'NOTE: Running noexec task 5 of 5')
        # One omitted task is accounted by BitBake's summary as pre-current.
        text = text.replace('NOTE: Running task 4 of 5', 'NOTE: Task already current 4 of 5')
        text = text.replace("which 0 didn't need to be rerun", "which 1 didn't need to be rerun")
        report = MOD.analyze(text, self.root/'stamps', self.root/'sstate')
        self.assertEqual(report['noexec_task_count'], 1)
        self.assertEqual(report['already_current_unlisted_tasks'], 1)
        self.assertEqual(report['unexplained_task_count'], 0)
        self.assertTrue(report['safe_to_execute_without_rebuild'])

    def test_missing_actual_recipe_stage_is_rejected(self):
        with self.assertRaises(ValueError):
            MOD.analyze(graph(self.target[:-1]), self.root/'stamps', self.root/'sstate')


if __name__ == '__main__':
    unittest.main()

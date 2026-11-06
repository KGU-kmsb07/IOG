"""Environment setup preserves installed packages and uses the running Python."""
import contextlib
import io
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import Lib_installer as installer


class InstallerTests(unittest.TestCase):
    def test_compatible_versions_are_kept_without_pip(self):
        with patch.object(installer.importlib.metadata, 'version', return_value='2.4.6'), \
                patch.object(installer.subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(installer.install_missing(['numpy>=1.26.4,<3']), 0)
        run.assert_not_called()

    def test_current_python_and_cuda_constraints_survive_duplicate_metadata(self):
        def version(name): return {'torch': '2.11.0+cu128', 'idna': '3.19'}[name]
        distributions = [SimpleNamespace(metadata={'Name': n}) for n in ('torch', 'idna', 'idna')]
        def run(command, **kwargs):
            self.assertEqual(command[:4], [installer.sys.executable, '-m', 'pip', 'install'])
            self.assertNotIn('--upgrade', command)
            self.assertEqual(command[-1], 'jax>=0.4.30')
            lines = Path(command[command.index('--constraint')+1]).read_text().splitlines()
            self.assertEqual(lines, ['idna==3.19', 'torch==2.11.0+cu128'])
            return SimpleNamespace(returncode=0)
        with patch.object(installer, 'dependency_status', return_value=dict(name='jax', version=None,
                compatible=False, requirement='jax>=0.4.30')), \
                patch.object(installer.importlib.metadata, 'distributions', return_value=distributions), \
                patch.object(installer.importlib.metadata, 'version', side_effect=version), \
                patch.object(installer.subprocess, 'run', side_effect=run), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(installer.install_missing(['jax>=0.4.30']), 0)

    def test_linux_mkl_conflict_is_fixed_without_changing_cuda(self):
        with patch.dict(os.environ, {'MKL_THREADING_LAYER': 'INTEL', 'CUDA_VISIBLE_DEVICES': '0'}, clear=True), \
                patch.object(installer.sys, 'platform', 'linux'):
            self.assertTrue(installer.configure_runtime()['changed'])
            self.assertEqual(os.environ['MKL_THREADING_LAYER'], 'GNU')
            self.assertEqual(os.environ['CUDA_VISIBLE_DEVICES'], '0')
            self.assertFalse(installer.configure_runtime()['changed'])
            os.environ['MKL_THREADING_LAYER'] = 'SEQUENTIAL'
            self.assertFalse(installer.configure_runtime()['changed'])

    def test_import_failure_reports_actual_error_and_current_python(self):
        with patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(
                returncode=1, stderr='ModuleNotFoundError: timesfm')) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            result = installer.verify_imports(['timesfm==3.0.2'])
        self.assertEqual(run.call_args.args[0][0], installer.sys.executable)
        self.assertFalse(result[0]['success'])
        self.assertIn('ModuleNotFoundError', result[0]['error'])

    def test_conda_runtime_uses_current_prefix_once_before_model_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root/'conda-meta').mkdir(); (root/'lib').mkdir()
            for name in ('libgcc_s.so.1', 'libstdc++.so.6'): (root/'lib'/name).touch()
            with patch.object(installer.sys, 'prefix', tmp), patch.object(installer.sys, 'platform', 'linux'), \
                    patch.object(installer, '_RUNTIME_LIBRARIES', {}), patch('ctypes.CDLL') as load:
                first = installer.configure_runtime(); installer.configure_runtime()
                self.assertEqual(load.call_count, 2)
                self.assertEqual(first['conda_runtime_libraries'],
                                 [str(root/'lib'/n) for n in ('libgcc_s.so.1', 'libstdc++.so.6')])
                self.assertEqual(first['errors'], [])

    def test_no_arguments_installs_all_groups_then_verifies(self):
        with patch.object(installer.sys, 'argv', ['Lib_installer.py']), \
                patch.object(installer, 'install_missing', return_value=0) as install, \
                patch.object(installer, 'verify_imports', return_value=[dict(success=True)]), \
                patch.object(installer, 'dependency_status', return_value=dict(compatible=True)), \
                patch.object(installer, 'inspect', return_value={}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(installer.main(), 0)
        self.assertEqual(install.call_args.args[0], installer.requirements())


if __name__ == '__main__':
    unittest.main()

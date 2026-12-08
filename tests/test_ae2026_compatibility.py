from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ae2claude_mcp import window_capture as capture

ROOT = Path(__file__).resolve().parents[1]


class AE2026WindowTests(unittest.TestCase):
    def test_release_beta_and_custom_paths(self):
        with patch.object(capture, 'AE_EXE', ''), patch.dict(os.environ, {'ProgramFiles': r'C:\Program Files'}):
            for product, exe in [('Adobe After Effects 2026', 'AfterFX.exe'),
                                 ('Adobe After Effects 2025', 'AfterFX.exe'),
                                 ('Adobe After Effects (Beta)', 'AfterFX (Beta).exe')]:
                path = rf'C:\Program Files\Adobe\{product}\Support Files\{exe}'
                self.assertTrue(capture.is_ae_process(path))
                self.assertTrue(capture.is_ae_process(path.upper()))
            for path in ['', r'C:\temp\AfterFX.exe',
                         r'C:\Program Files\Adobe\Adobe After Effects 2026\Support Files\not-AE.exe',
                         r'C:\Program Files\Adobe\Adobe After Effects 2026\Support Files\AfterFX.exe.extra']:
                self.assertFalse(capture.is_ae_process(path))
        custom = r'D:\Adobe\Adobe After Effects 2026\Support Files\AfterFX.exe'
        with patch.object(capture, 'AE_EXE', custom):
            self.assertTrue(capture.is_ae_process(custom))
            self.assertFalse(capture.is_ae_process(r'C:\Program Files\Adobe\Adobe After Effects (Beta)\Support Files\AfterFX (Beta).exe'))

    def test_release_and_beta_together_are_ambiguous(self):
        rows = [{'class': 'AE_CApplication_26.0'}, {'class': 'AE_CApplication_27.0'}]
        self.assertEqual(capture.select_dialogs(rows, lambda _: 0)[2], 'ambiguous_ae_instances')


@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'requires PowerShell 7 on Windows')
class AE2026InstallerTests(unittest.TestCase):
    def run_verify(self, option, installed=True, missing_panel=False):
        with tempfile.TemporaryDirectory(prefix='ae2026-') as directory:
            base = Path(directory)
            source, adobe = base / 'source', base / 'Adobe'
            (source / 'build/Release').mkdir(parents=True)
            (source / 'scripts').mkdir()
            (source / 'presets').mkdir()
            panel = Path('ae2claude_mcp/panel2/cosine-sway.jsx')
            (source / panel.parent).mkdir(parents=True)
            (source / panel).write_text('fixture')
            names = ['build/Release/AE2Claude.aex', 'ae2claude_server.py', 'ae_bridge.py',
                     'ae_native_protocol.py', 'ae_window_placement.py', 'ae2claude']
            for name in names:
                (source / name).write_text('fixture')
            if installed:
                plugins = adobe / 'Adobe After Effects 2026/Support Files/Plug-ins'
                plugins.mkdir(parents=True)
                if not missing_panel:
                    (plugins / panel.parent).mkdir(parents=True)
                    (plugins / panel).write_text('fixture')
                for name in names:
                    (plugins / Path(name).name).write_text('fixture')
            args = ['pwsh', '-NoProfile', '-File', str(ROOT / 'tools/sync-installation.ps1'),
                    '-Mode', 'Verify', '-ProjectRoot', str(source), '-AdobeRoot', str(adobe), *option]
            return subprocess.run(args, capture_output=True, encoding='utf-8', timeout=30)

    def test_explicit_2026_and_all_supported_verify_real_fixture_files(self):
        for option in [['-Target', 'Adobe After Effects 2026'], ['-AllSupported']]:
            with self.subTest(option=option):
                result = self.run_verify(option)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                report = json.loads(result.stdout)
                self.assertTrue(report['ok'])
                self.assertEqual(report['targets'][0]['target'], 'Adobe After Effects 2026')
                self.assertEqual(report['targets'][0]['mismatchCount'], 0)

    def test_missing_panel_script_is_reported(self):
        result = self.run_verify(['-Target', 'Adobe After Effects 2026'], missing_panel=True)
        report = json.loads(result.stdout)
        self.assertFalse(report['ok'])
        self.assertEqual(report['targets'][0]['differences'][0]['label'], 'ae2claude_mcp/panel2/cosine-sway.jsx')

    def test_missing_2026_is_distinct_from_unsupported_target(self):
        result = self.run_verify(['-Target', 'Adobe After Effects 2026'], installed=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('installation was not found', result.stderr)

    def test_arbitrary_target_remains_rejected(self):
        result = self.run_verify(['-Target', '..'])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Unsupported or ambiguous target', result.stderr)

#!/usr/bin/env python3
"""Exercise the runtime's LSFG HUD setting against real INI files."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include "settings.h"
#include "input_bind.h"

/* The production settings module delegates unrelated input mappings here. */
bool bind_settings_load(const char *key, const char *value) { return false; }
void bind_settings_save(FILE *file) {}

int main(int argc, char **argv) {
    if (argc != 2) return 1;
    settings_load();
    if (!strcmp(argv[1], "enable")) {
        g_settings.lsfg_hud = true;
        settings_save();
    } else if (!strcmp(argv[1], "reset")) {
        settings_reset_defaults();
        settings_save();
    }
    printf("%d %d %d %d\n", g_settings.lsfg, g_settings.lsfg_hud, g_settings.lsfg_mult, g_settings.lsfg_flow);
    return 0;
}
'''


class LsfgHudSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix='totk-lsfg-settings-')
        cls.addClassCleanup(directory.cleanup)
        cls.directory = Path(directory.name)
        source = cls.directory / 'settings_test.c'
        cls.binary = cls.directory / 'settings_test'
        source.write_text(HARNESS)
        subprocess.run([os.environ.get('CC', 'clang'), '-std=gnu11', '-I', str(ROOT / 'runtime'), str(source),
                        str(ROOT / 'runtime/settings.c'), '-o', str(cls.binary)], check=True)

    def read_settings(self, ini, action='show'):
        result = subprocess.run([str(self.binary), action], check=True, capture_output=True, text=True,
                                env={**os.environ, 'LARECOMP_SETTINGS': str(ini)})
        return tuple(map(int, result.stdout.split()))

    def test_legacy_ini_defaults_hud_off(self):
        ini = self.directory / 'legacy.ini'
        ini.write_text('lsfg = 1\nlsfg_mult = 3\nlsfg_flow = 50\n')
        self.assertEqual(self.read_settings(ini), (1, 0, 3, 50))

    def test_hud_setting_persists_when_lsfg_is_off(self):
        ini = self.directory / 'saved.ini'
        ini.write_text('lsfg = 0\nlsfg_mult = 4\nlsfg_flow = 25\n')
        self.assertEqual(self.read_settings(ini, 'enable'), (0, 1, 4, 25))
        self.assertEqual(self.read_settings(ini), (0, 1, 4, 25))

    def test_reset_restores_hud_default(self):
        ini = self.directory / 'reset.ini'
        ini.write_text('lsfg = 1\nlsfg_hud = 1\n')
        self.assertEqual(self.read_settings(ini), (1, 1, 2, 75))
        self.assertEqual(self.read_settings(ini, 'reset'), (0, 0, 2, 75))
        self.assertEqual(self.read_settings(ini), (0, 0, 2, 75))


if __name__ == '__main__':
    unittest.main()

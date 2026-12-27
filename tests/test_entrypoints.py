import subprocess
import sys


def test_catalog_without_site_packages():
    for suffix in ('', '.download_art', '.prepare_ur'):
        subprocess.run([sys.executable, '-S', '-m', 'nonebot_plugin_hvv_acgn.catalog' + suffix, '--help'],
                       check=True, capture_output=True)


def test_localstore_overrides_at_plugin_load(tmp_path):
    subprocess.run([sys.executable, '-c', '''
import sys
from pathlib import Path
import nonebot
root = Path(sys.argv[1])
name = 'nonebot_plugin_hvv_acgn'
nonebot.init(driver='~none', localstore_plugin_data_dir={name: root/'save'},
             localstore_plugin_cache_dir={name: root/'cache'})
plugin = nonebot.load_plugin(name)
assert plugin.metadata.name == '四万分之一'
from nonebot_plugin_hvv_acgn import _plugin
assert _plugin._DB_PATH == root/'save'/'game.sqlite3'
assert _plugin._CACHE_DIR == root/'cache'/'card-images'
''', str(tmp_path)], check=True)

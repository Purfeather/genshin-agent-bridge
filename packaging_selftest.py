"""SPDX-License-Identifier: GPL-3.0-or-later. 清单生成回归；不加载实时模块或操作桌面。"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
checks = []


def check(name, passed):
    checks.append(dict(test=name, passed=bool(passed)))
    assert passed, name


with tempfile.TemporaryDirectory(prefix='genshin llm bridge ') as folder:
    fixture = Path(folder).resolve()
    assert fixture.is_relative_to(Path(tempfile.gettempdir()).resolve())
    shutil.copyfile(ROOT / 'update_artifacts.py', fixture / 'update_artifacts.py')

    def generate():
        return subprocess.run([sys.executable, '-X', 'utf8', '-B', str(fixture / 'update_artifacts.py')],
                              capture_output=True, text=True, timeout=10)

    result = generate()
    check('missing_runtime_rejected_without_manifest', result.returncode == 1 and not (fixture / 'ARTIFACTS.json').exists())
    for name in ('debug_tool.py', 'dialogue.py', 'vision.exe', 'capture.exe'):
        (fixture / name).write_bytes(b'owned dummy file, never executed')
    result = generate()
    check('empty_assets_rejected', result.returncode == 1 and not (fixture / 'ARTIFACTS.json').exists())
    (fixture / 'assets').mkdir()
    (fixture / 'assets' / 'template.png').write_bytes(b'owned dummy template')
    result = generate()
    manifest = json.loads((fixture / 'ARTIFACTS.json').read_text(encoding='utf-8'))
    check('complete_runtime_accepted', result.returncode == 0 and len(manifest['files']) == 5)
    check('absolute_paths_belong_to_this_copy', all(Path(f['path']).is_absolute() and Path(f['path']).is_relative_to(fixture)
                                                for f in manifest['files']))
    check('hashes_and_lengths_match', all(hashlib.sha256(Path(f['path']).read_bytes()).hexdigest() == f['sha256']
                                        and Path(f['path']).stat().st_size == f['bytes'] for f in manifest['files']))
    (fixture / 'assets' / 'second.png').write_bytes(b'new owned template')
    result = generate()
    manifest = json.loads((fixture / 'ARTIFACTS.json').read_text(encoding='utf-8'))
    check('all_assets_included_on_explicit_regeneration', result.returncode == 0 and len(manifest['files']) == 6)

print(json.dumps(dict(passed=len(checks) == 6 and all(t['passed'] for t in checks), tests=checks, desktop_actions=0)))

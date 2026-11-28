"""SPDX-License-Identifier: GPL-3.0-or-later. 构建后显式生成本机版本清单。"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    # 与启动器的运行时白名单保持一致；不要加入认证、截图或日志。
    core = [ROOT / name for name in ('debug_tool.py', 'dialogue.py', 'vision.exe', 'capture.exe')]
    assets = sorted(p for p in (ROOT / 'assets').rglob('*') if p.is_file())
    missing = [p.name for p in core if not p.is_file()]
    if missing or not assets:
        print('Missing runtime files: ' + ', '.join(missing or ['assets/']))
        return 1
    files = []
    for path in core + assets:
        data = path.read_bytes()
        files.append(dict(path=str(path), sha256=hashlib.sha256(data).hexdigest(), bytes=len(data)))
    # 绝对路径只写入本机忽略文件；移动目录后要重新生成。
    (ROOT / 'ARTIFACTS.json').write_text(json.dumps(dict(files=files), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Generated ARTIFACTS.json for {len(files)} runtime files.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

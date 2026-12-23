"""离线单测引导：把外层仓库根加入导入路径（get_res_path 锚定 Core 目录，不受 cwd 影响）"""

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import os, runpy
from pathlib import Path
home = Path(__file__).resolve().parent
os.environ["WORKBENCH_HOME"] = str(home)
runpy.run_path(str(home / "应用" / "桌面程序" / "main.py"), run_name="__main__")

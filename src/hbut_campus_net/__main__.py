"""支持 `python -m hbut_campus_net` 启动。"""
import sys

from .app import main

if __name__ == "__main__":
    sys.exit(main())

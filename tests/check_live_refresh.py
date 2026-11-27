"""旧检查入口兼容跳转：当前应用仅使用公开行情。"""
from check_live_public import main

if __name__ == "__main__":
    raise SystemExit(main())

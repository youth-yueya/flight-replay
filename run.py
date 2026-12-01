import argparse
import socket

import uvicorn


def _lan_ip() -> str:
    """探测本机局域网 IPv4，用于提示队友访问地址。失败时回退 127.0.0.1。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))  # 只建立路由，不发实际数据
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the local flight replay workspace.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="0.0.0.0",
                        help="监听地址；默认 0.0.0.0 允许局域网访问，改为 127.0.0.1 仅本机")
    args = parser.parse_args()

    print()
    print("=" * 58)
    print("  苍穹裁决已启动")
    print(f"  自己访问：http://127.0.0.1:{args.port}")
    if args.host == "0.0.0.0":
        print(f"  队友访问：http://{_lan_ip()}:{args.port}")
    print("=" * 58)
    print()

    uvicorn.run("backend.app:app", host=args.host, port=args.port)

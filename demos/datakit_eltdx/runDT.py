"""eltdx 实时行情 datakit 最小示例。

前置：
  1. 已安装 eltdx==3.3.7（或使用 Dockerfile.eltdx 构建的镜像）；
  2. 主机能访问行情主站 7709 端口；
  3. 先 export WTPY_ELTDX_CONFIG=<本目录>/eltdx.yaml（默认就取同目录的 eltdx.yaml）。

运行：
    python demos/datakit_eltdx/runDT.py
    # 或者用启动器（带环境变量开关与有界退出释放）：
    WTPY_ELTDX_CONFIG=demos/datakit_eltdx/eltdx.yaml python deploy/docker/run_datakit.py

与 demos/datakit_stk/runDT.py 的差别：这里显式把 EltdxParser 注册进引擎，并在退出时
调用 release()——disconnect()/release() 都是幂等的，容器里由启动器加墙钟上限。
"""

import os
import time

from wtpy import WtDtEngine
from wtpy.apps import EltdxParser, load_parser_config

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.getenv("WTPY_ELTDX_CONFIG") or os.path.join(HERE, "eltdx.yaml")


def main() -> int:
    env = WtDtEngine()
    env.initialize()

    # 契约第九节：from_config 在 enabled=false 时直接报错，启用决策留给启动器。
    parser = EltdxParser.from_config(CONFIG)
    parser.init(env)
    # 原生接口名就是 add_exetended_parser（原库拼写如此，不要“修正”它）。
    env.add_exetended_parser(parser)
    print("eltdx parser %r 已注册，配置订阅 %d 只" % (parser.id(), len(load_parser_config(CONFIG).codes)))

    try:
        env.run(True)
        print("press ctrl-c to exit")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("stopping")
    finally:
        # 先 disconnect（带超时 join worker），再 release 清空目标集合。
        parser.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

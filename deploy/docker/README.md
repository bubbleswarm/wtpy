# wtpy Docker / Compose 部署

## 安全边界

默认命令只构建镜像并启动监控服务。行情采集和 CTA 服务位于 trading profile，不会随普通 docker compose up 启动。模板中的外部行情账号、CTP 交易通道和执行器也默认禁用，因此这不是可直接实盘的配置。

运行镜像是 Linux x86-64、CPython 3.14（基座 python:3.14-slim-bookworm 固定 digest，当前对应 3.14.10）、非 root 用户 10001，默认镜像标签为 wtpy:0.9.9.3-py314。不要把 Windows 的虚拟环境或 DLL 复制进镜像；.dockerignore 已排除 .venv、.pylibs*、.wheels、pip 临时目录、tmp*/.tmp* 与 pytest 沙箱等本机构建残留，构建上下文不会包含这些内容。

## 构建与验证

镜像基座固定为 python:3.14-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d。该 digest 当前对应 CPython 3.14.10、Debian bookworm-slim（OCI index 构建于 2026-11-24），滚动标签 python:3.14-slim-bookworm 与 python:3.14.10-slim-bookworm 指向同一镜像。Dockerfile 与 compose.yaml 两处必须同步修改；需要重新解析时执行：

~~~bash
docker buildx imagetools inspect python:3.14-slim-bookworm
# 或 docker manifest inspect python:3.14-slim-bookworm
~~~

镜像标签默认为 wtpy:0.9.9.3-py314，可用 WTPY_IMAGE 覆盖镜像名，用 WTPY_BASE_IMAGE 覆盖基座。构建工具链在 Dockerfile 中锁定为 pip 26.3、setuptools 84.2.1、wheel 0.48.0，运行时生产依赖全部来自 deploy/docker/constraints.txt 的 35 个锁包（34 行运行时闭包 + 1 行 packaging 构建链），与 3 个构建工具分开锁定，安装命令里不再追加旧 pin。

构建阶段的网络鲁棒性：pip 为某些项目请求的索引页很大（例如 pypi.org/simple/pydantic-core 约 8.3 MB）。如果索引响应中途被截断，pip 会把该项目判为"没有任何可用发行版"，最终报 ResolutionImpossible——这是传输问题，不是锁冲突，不要去改 constraints.txt。镜像因此在 ENV 里设置 PIP_DEFAULT_TIMEOUT=180、PIP_RETRIES=10，并在构建工具链安装与项目安装命令上显式重复 --timeout 180 --retries 10（两处都覆盖，不依赖单一入口）；项目安装还加了 --only-binary=:all: 保持 wheel-only，无编译器的镜像不会静默改走源码构建；命令上另有一次幂等整体重试，两次都失败仍会让构建失败。**构建失败时应按此重试/换 wheelhouse，而不是去改 constraints.txt 的版本**；若构建机与 PyPI 的链路仍不稳定，可先 pip download 出一份 wheelhouse，再用 --no-index --find-links 离线安装。镜像内自检会对 constraints.txt 的每个 pin（含 pydantic-core）逐一比对已安装版本并执行 pip check，因此"全新环境是否装对"由自检覆盖。

在项目根目录执行：

~~~bash
sudo docker compose build
sudo docker compose run --rm --no-deps monitor /opt/wtpy/src/deploy/docker/verify_runtime.py
~~~

自检通过时退出码为 0，并打印 status 为 ok 的 JSON 报告；任一检查失败即以非零退出码中止并输出失败明细。校验内容包括：

- 解释器为 CPython 3.14，ctypes 数据模型为 Linux LP64（指针 8 字节、c_long 8 字节、c_longdouble 16 字节、小端）；
- 构建工具链版本与锁定值一致（pip 26.3、setuptools 84.2.1、wheel 0.48.0）；
- 依赖：pip check 无冲突，constraints.txt 的 35 个锁包（34 行运行时闭包 + packaging 构建链）与 wtpy 元数据声明的 14 个精确 pin 均与已安装版本逐一比对一致；
- NumPy/pandas C ABI：pandas 编译扩展齐全，其声明的 numpy 版本约束被满足，核心扩展以 RTLD_NOW 加载成功，并完成一次 numpy 与 pandas 之间的计算往返；
- 结构体布局：以 tests/abi/abi_spec.py 为单一事实源，逐字段核对 5 个核心 ctypes 结构体的 _pack_、sizeof 与偏移，以及对应 numpy 记录 dtype 的字段顺序、宽度与偏移（共 106 个字段）；该 spec 是必需项，镜像中缺失即使自检失败，不会退回 status ok；
- ctypes 对接：libWtPorter、libWtDtPorter、libWtBtPorter、libWtDtServo 四个 porter 以 RTLD_NOW 载入并返回版本号；
- 监控静态文件齐全，安装包内全部 SO 经 ldd 检查无 not found（两个旧 USTP 适配器按下文单独列出）；
- 六个命名卷挂载点（monitor、deploy、datakit、cta、run、storage）各带一个 chown 到 10001 的 .keep 占位文件，并以运行时 UID 做真实写入探测；这保证全新命名卷首次挂载时 Docker 会把镜像目录属主复制进卷，不会因卷根是 root 而写不进去；
- 实例化实盘、回测、datakit 和数据服务引擎：**每个引擎都在独立子解释器中实例化并释放**。WonderTrader 原生日志会注册进程级全局 spdlog logger `root`，同进程内创建第二个引擎会直接 abort（`logger with name 'root' already exists`），因此父进程只按退出码汇总；子进程 abort（SIGABRT）、崩溃、非零退出或超时都会被明确报为失败，不会被当作通过。

它不连接行情或交易柜台。镜像的默认命令就是该自检，因此也可直接运行：

~~~bash
sudo docker compose run --rm --no-deps monitor
~~~

## 启动监控

~~~bash
sudo docker compose up -d monitor
sudo docker compose ps
sudo docker compose logs -f monitor
curl -fsS http://127.0.0.1:8099/hasbt
~~~

宿主机监听所有网卡（0.0.0.0:8099），监控页面为：

~~~text
http://127.0.0.1:8099/console/index.html
http://127.0.0.1:8099/mobile/index.html
~~~

现在 8099 绑定在所有网卡上，局域网内可直接用 `http://<ryzen的IP>:8099/console/index.html` 访问；在不安全的网络中，仍建议用 SSH 隧道替代直接暴露：

~~~bash
ssh -L 8099:127.0.0.1:8099 ryzen
~~~

⚠️ 该端口现在对全网段开放，控制台带管理功能且使用内置超管账号，**切勿直接暴露到公网**。正式对外访问必须再配置 HTTPS 反向代理、强认证、IP 白名单和审计。

### 监控访问令牌（可选）

`WTPY_MONITOR_TOKEN` 在根目录 `.env` 中设置，参考 env.example。留空（默认）时令牌认证关闭，只使用浏览器会话登录，登录响应里也不会返回 token。

启用时该值被当作 AES 密钥：按 UTF-8 编码后必须正好是 16、24 或 32 字节（对应 AES-128/192/256）。长度不符或无法按 UTF-8 编码时，监控进程在启动阶段直接抛 ValueError 并以非零码退出，不会带着弱密钥继续服务。

令牌在登录成功时签发（默认 360 分钟过期），并且与签发时的密钥绑定。因此更换 `WTPY_MONITOR_TOKEN` 后，此前签发的令牌全部立即失效，必须用新密钥重新登录换取新令牌。内置默认密钥已由 13 字节的旧值改为 16 字节的 `WtMonSvr@2021###`：旧默认长度不满足 AES 要求，实际上无法签发可用令牌，所以升级后不存在需要迁移的旧默认密钥令牌——直接用新默认值，或自备 16/24/32 字节的密钥即可。

## 行情和 CTA

配置文件位于 deploy/docker/config，基础合约文件从 demos/common 只读挂载。

**挂载拓扑**：所有 bind 挂载都是兄弟关系，不存在"只读父挂载里再套子挂载"。datakit 挂载 `./deploy/docker/config/datakit:/etc/wtpy/datakit:ro`，CTA 挂载 `./deploy/docker/config/cta:/etc/wtpy/cta:ro`，两者再各自挂载 `./demos/common:/etc/wtpy/common:ro`；`/etc/wtpy`、`/etc/wtpy/{common,cta,datakit}`、`/opt/wtpy/strategy` 都在 Dockerfile 构建期预建并 chown 到 10001。原因是：如果先把 `./deploy/docker/config` 挂到只读的 `/etc/wtpy`，再挂 `/etc/wtpy/common`，runc 需要在只读父挂载内创建挂载点，会以 `mkdirat .../merged/etc/wtpy/common: read-only file system` 失败，容器根本起不来（ryzen 验收实测）。因此新增配置目录或公共文件时，必须保持同级挂载，并同步在 Dockerfile 预建挂载点；tests/docker_runtime 有回归测试守住这两条。

启动前必须：

1. 替换 datakit/mdparsers.yaml 中的行情参数，并确认授权和连接参数。
2. 将自有 CTA 策略放入 deploy/docker/strategy，配置 WTPY_STRATEGY_FILE、WTPY_STRATEGY_CLASS 和 WTPY_STRATEGY_KWARGS。
3. 审查 cta/tdtraders.yaml、executers.yaml、风控、费用、合约、交易时段和状态恢复配置。
4. 先完成 Linux 回测和仿真。仅在明确接受下单风险后启用交易通道和执行器。

显式启动整个 trading profile：

~~~bash
sudo docker compose --profile trading up -d datakit
sudo docker compose --profile trading logs -f datakit
# 确认行情已就绪后才继续：
sudo docker compose --profile trading up -d cta
~~~

depends_on 只保证容器启动顺序，不代表行情登录成功。CTA 使用 restart: no，避免未验证订单和持仓恢复前自动重启导致重复报单。

datakit 与 CTA 通过命名卷共享 /var/lib/wtpy/run/exchange.membin。如果实际验证表明共享内存还依赖 IPC 命名空间，再同时为两个服务配置 ipc: host；不要未经验证直接开放该设置。

不要让 Docker 同时管理同一策略进程和 WtMonSvr WatchDog 管理的同名策略组。两种方式只能选择一种作为进程管理者。

## 持久化与升级

Compose 命名卷保存监控状态、行情数据、CTA 状态、日志和共享运行目录。备份这些卷及 deploy/docker/config，不要只备份镜像。

升级时使用新的不可变镜像标签，先在独立环境构建和自检，再停止 CTA、停止 datakit、备份数据并切换。不要在正在运行的容器内 pip install -U。

常用命令：

~~~bash
sudo docker compose ps
sudo docker compose logs --tail 200 monitor
sudo docker compose down
# 仅停止显式启动过的交易服务：
sudo docker compose --profile trading stop cta datakit
~~~

docker compose down 默认保留命名卷；不要对生产数据使用 down -v。

## 已知原生库限制

随项目发布的两个旧版 USTP 接口库依赖 libssl.so.10 和 libcrypto.so.10，bookworm 官方源不提供该 ABI。自检会将 parsers/libUSTPmduserapiAF.so 和 traders/libUSTPtraderapiAF.so 明确列入 legacy_ustp_adapters_unavailable；其余任何原生库缺依赖仍会使自检失败。当前默认监控、CTP 和共享内存配置不使用这两个 USTP 库。

如果确需 USTP/Femas 柜台，应取得与目标系统匹配且来源可信的接口库和 WonderTrader 适配器，重新构建并完整回测、仿真；不要随意创建 libssl.so.10 软链接来绕过检查。

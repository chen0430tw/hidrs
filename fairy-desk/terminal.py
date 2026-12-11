#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FAIRY-DESK 内置终端 - 真实 PTY 会话

通过 WebSocket 把一个真实的伪终端桥接到浏览器端的 xterm.js，
中屏控制台的「终端」标签因此可以运行任意命令，包括 vim、top、claude
这类全屏 TUI 程序。

两套后端，接口一致：
  POSIX (Linux/macOS) - 标准库 pty.fork()
  Windows             - ConPTY，经 pywinpty 调用

安全模型（终端等于 shell 权限，必须收紧）：
  1. 令牌      - 进程启动时生成随机 token，WebSocket 必须携带才能连接
  2. 来源校验  - 校验 Origin 头，阻止其它网站借用户浏览器连接（CORS 绕过）
  3. 回环限制  - 默认只接受来自 127.0.0.1/::1 的连接，局域网需显式开启
  4. 会话上限  - 限制并发会话数，避免资源耗尽
"""

import json
import logging
import os
import secrets
import shutil
import threading
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

IS_WINDOWS = os.name == 'nt'

# ------------------------------------------------------------
# 后端探测
# ------------------------------------------------------------

if IS_WINDOWS:
    try:
        from winpty import PtyProcess

        BACKEND_AVAILABLE = True
        BACKEND_UNAVAILABLE_REASON = ''
    except ImportError:
        PtyProcess = None
        BACKEND_AVAILABLE = False
        BACKEND_UNAVAILABLE_REASON = (
            'Windows 终端依赖 pywinpty，当前未安装。'
            '请在项目目录执行：pip install -r requirements.txt'
            '（注意 ttyd 是 C 程序不是 Python 包，pip install ttyd 不会成功）'
        )
else:
    PtyProcess = None
    try:
        import fcntl
        import pty
        import struct
        import termios

        BACKEND_AVAILABLE = True
        BACKEND_UNAVAILABLE_REASON = ''
    except ImportError:  # pragma: no cover - 非常规 POSIX 环境才触发
        BACKEND_AVAILABLE = False
        BACKEND_UNAVAILABLE_REASON = '当前系统缺少 pty 模块，无法创建终端。'

# 每次从终端读取的最大长度
READ_CHUNK = 65536

# 并发会话上限，防止反复开标签页耗尽资源
MAX_SESSIONS = 8

# 本次进程的终端访问令牌，启动时随机生成，不落盘
TERMINAL_TOKEN = secrets.token_urlsafe(32)

_active_sessions = 0
_sessions_lock = threading.Lock()

_LOOPBACK = {'127.0.0.1', '::1', 'localhost', '::ffff:127.0.0.1'}


# ------------------------------------------------------------
# 配置
# ------------------------------------------------------------

def _terminal_config(config):
    """读取 terminal 配置段，缺失时回落到默认值"""
    cfg = (config or {}).get('terminal') or {}
    return {
        'enabled': cfg.get('enabled', True),
        'shell': cfg.get('shell', ''),
        'cwd': cfg.get('cwd', ''),
        'allow_remote': cfg.get('allow_remote', False),
        'allowed_origins': cfg.get('allowed_origins', []) or [],
    }


def resolve_shell(cfg):
    """
    决定启动哪个 shell。

    POSIX   : 配置 > $SHELL > /bin/bash > /bin/sh
    Windows : 配置 > powershell.exe > pwsh.exe > cmd.exe > %COMSPEC%
    找不到返回 None。
    """
    configured = (cfg or {}).get('shell')

    if IS_WINDOWS:
        candidates = [configured, 'powershell.exe', 'pwsh.exe', 'cmd.exe',
                      os.environ.get('COMSPEC')]
        for candidate in candidates:
            if not candidate:
                continue
            # 配置里可能给的是绝对路径，也可能只是命令名
            if os.path.isfile(candidate):
                return candidate
            found = shutil.which(candidate)
            if found:
                return found
        return None

    for candidate in (configured, os.environ.get('SHELL'), '/bin/bash', '/bin/sh'):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def resolve_cwd(cfg):
    """终端的起始目录：配置 > 项目根目录 > 用户主目录"""
    configured = (cfg or {}).get('cwd')
    if configured and os.path.isdir(os.path.expanduser(configured)):
        return os.path.expanduser(configured)
    repo_root = Path(__file__).resolve().parent.parent
    if repo_root.is_dir():
        return str(repo_root)
    return os.path.expanduser('~')


def availability(config):
    """
    汇报终端当前是否可用，不可用时给出具体原因。

    返回 (available: bool, reason: str)
    """
    cfg = _terminal_config(config)
    if not cfg['enabled']:
        return False, '终端已在 config.json 中禁用（terminal.enabled = false）'
    if not BACKEND_AVAILABLE:
        return False, BACKEND_UNAVAILABLE_REASON
    if resolve_shell(cfg) is None:
        if IS_WINDOWS:
            return False, '未找到可用的 shell（已尝试 powershell.exe、pwsh.exe、cmd.exe）'
        return False, '未找到可用的 shell（已尝试 $SHELL、/bin/bash、/bin/sh）'
    return True, ''


# ------------------------------------------------------------
# 准入校验
# ------------------------------------------------------------

def origin_allowed(request, cfg):
    """
    校验请求来源。

    全局启用了 CORS(app)，任意网站都能跨域读到普通接口；终端接口必须自己
    把关，否则用户访问恶意页面时，该页面可以取走 token 再连上 shell。

    无 Origin 头（同源导航、curl）放行；有则必须与本服务同主机，或在
    allowed_origins 白名单中。
    """
    origin = request.headers.get('Origin')
    if not origin:
        return True
    if origin in (cfg or {}).get('allowed_origins', []):
        return True
    try:
        origin_host = urlsplit(origin).netloc.lower()
    except ValueError:
        return False
    return bool(origin_host) and origin_host == (request.host or '').lower()


def remote_allowed(request, cfg):
    """默认只允许回环地址连接终端；局域网访问需在配置中显式开启"""
    if (cfg or {}).get('allow_remote'):
        return True
    return (request.remote_addr or '') in _LOOPBACK


# ------------------------------------------------------------
# 会话后端：两种实现，接口一致
#   read()              阻塞读取，返回 str；对端关闭时返回 ''
#   write(data: str)    写入终端
#   resize(rows, cols)  调整窗口，使 TUI 正确重排
#   close()             终止子进程并回收资源
# ------------------------------------------------------------

class PosixSession:
    """基于标准库 pty.fork() 的会话（Linux / macOS）"""

    def __init__(self, shell, cwd, rows, cols):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            # 子进程：任何异常都不能抛回 Flask，必须 _exit
            try:
                os.chdir(cwd)
                os.environ['TERM'] = 'xterm-256color'
                os.environ['COLORTERM'] = 'truecolor'
                os.environ['FAIRY_DESK_TERMINAL'] = '1'
                # 以登录 shell 启动，确保读取用户 profile（PATH 中才有 claude）
                os.execvp(shell, [shell, '-l'])
            except Exception:
                os._exit(1)
        self.resize(rows, cols)

    def read(self):
        try:
            data = os.read(self.fd, READ_CHUNK)
        except OSError:
            return ''
        return data.decode('utf-8', errors='replace')

    def write(self, data):
        os.write(self.fd, data.encode('utf-8'))

    def resize(self, rows, cols):
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ,
                        struct.pack('HHHH', rows, cols, 0, 0))
        except OSError:
            pass

    def close(self):
        import signal as _signal
        try:
            os.close(self.fd)
        except OSError:
            pass
        for sig in (_signal.SIGHUP, _signal.SIGKILL):
            try:
                os.kill(self.pid, sig)
            except (ProcessLookupError, OSError):
                break
            try:
                if os.waitpid(self.pid, os.WNOHANG)[0] == self.pid:
                    return
            except ChildProcessError:
                return
        try:
            os.waitpid(self.pid, 0)
        except (ChildProcessError, OSError):
            pass


class WindowsSession:
    """基于 ConPTY 的会话，经 pywinpty 调用（Windows）"""

    def __init__(self, shell, cwd, rows, cols):
        env = dict(os.environ)
        # ConPTY 本身不需要 TERM，但 claude 等 CLI 会据此决定是否启用彩色与 TUI
        env['TERM'] = 'xterm-256color'
        env['FAIRY_DESK_TERMINAL'] = '1'
        self.proc = PtyProcess.spawn(
            [shell], cwd=cwd, env=env, dimensions=(rows, cols)
        )

    def read(self):
        try:
            return self.proc.read(READ_CHUNK)
        except EOFError:
            return ''
        except Exception:
            return ''

    def write(self, data):
        self.proc.write(data)

    def resize(self, rows, cols):
        try:
            self.proc.setwinsize(rows, cols)
        except Exception:
            pass

    def close(self):
        try:
            self.proc.close(force=True)
        except Exception:
            # close 失败时退回强制结束，确保不残留子进程
            try:
                self.proc.terminate(force=True)
            except Exception:
                pass


def create_session(shell, cwd, rows, cols):
    """按平台创建会话。供 register() 与测试使用。"""
    if IS_WINDOWS:
        return WindowsSession(shell, cwd, rows, cols)
    return PosixSession(shell, cwd, rows, cols)


def _clamp(value, default):
    """把前端传来的行列数限制在合理范围，避免非法 ioctl 参数"""
    try:
        return max(1, min(int(value), 1000))
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------
# WebSocket 路由
# ------------------------------------------------------------

def register(sock, get_config, on_event=None):
    """
    在 flask-sock 实例上注册 /ws/terminal 路由。

    sock       - flask_sock.Sock 实例
    get_config - 返回当前全局配置 dict 的可调用对象
    on_event   - 可选，记录审计日志的回调 (level, message)
    """

    def log(level, message):
        logger.info(message) if level == 'info' else logger.warning(message)
        if on_event:
            try:
                on_event(level, message)
            except Exception:
                pass

    @sock.route('/ws/terminal')
    def terminal_socket(ws):
        global _active_sessions

        from flask import request

        cfg = _terminal_config(get_config())
        peer = request.remote_addr or 'unknown'

        # ---- 准入检查：任何一项不过都直接关闭 ----
        available, reason = availability(get_config())
        if not available:
            ws.send(f'\r\n\x1b[31m终端不可用：{reason}\x1b[0m\r\n')
            return
        if not origin_allowed(request, cfg):
            log('warning', f'终端连接被拒绝（来源不被信任）: {peer}')
            ws.send('\r\n\x1b[31m终端连接被拒绝：请求来源不被信任。\x1b[0m\r\n')
            return
        if not remote_allowed(request, cfg):
            log('warning', f'终端连接被拒绝（非本机地址）: {peer}')
            ws.send(
                '\r\n\x1b[31m终端连接被拒绝：仅允许本机访问。\x1b[0m\r\n'
                '如需局域网访问，请在 config.json 中设置 '
                'terminal.allow_remote = true（请确认网络环境可信）。\r\n'
            )
            return
        if not secrets.compare_digest(request.args.get('token', ''), TERMINAL_TOKEN):
            log('warning', f'终端连接被拒绝（令牌无效）: {peer}')
            ws.send('\r\n\x1b[31m终端连接被拒绝：令牌无效，请刷新页面重试。\x1b[0m\r\n')
            return

        with _sessions_lock:
            if _active_sessions >= MAX_SESSIONS:
                ws.send(f'\r\n\x1b[31m终端会话数已达上限（{MAX_SESSIONS}）。\x1b[0m\r\n')
                return
            _active_sessions += 1

        shell = resolve_shell(cfg)
        cwd = resolve_cwd(cfg)
        rows = _clamp(request.args.get('rows'), 24)
        cols = _clamp(request.args.get('cols'), 80)

        session = None
        try:
            session = create_session(shell, cwd, rows, cols)
            log('info', f'终端会话已建立: shell={shell} cwd={cwd} peer={peer}')

            stop = threading.Event()

            def pump_output():
                """唯一向 ws 写数据的线程，避免并发 send"""
                try:
                    while not stop.is_set():
                        data = session.read()
                        if not data:
                            break
                        ws.send(data)
                except Exception:
                    pass
                finally:
                    stop.set()
                    try:
                        ws.close()
                    except Exception:
                        pass

            reader = threading.Thread(target=pump_output, daemon=True)
            reader.start()

            # 主线程只负责读取客户端消息并写入终端
            while not stop.is_set():
                message = ws.receive()
                if message is None:
                    break
                try:
                    payload = json.loads(message)
                except (ValueError, TypeError):
                    continue
                kind = payload.get('type')
                if kind == 'input':
                    data = payload.get('data', '')
                    if isinstance(data, str) and data:
                        try:
                            session.write(data)
                        except Exception:
                            break
                elif kind == 'resize':
                    session.resize(_clamp(payload.get('rows'), 24),
                                   _clamp(payload.get('cols'), 80))
        except Exception as exc:
            logger.warning(f'终端会话异常: {exc}')
        finally:
            if session is not None:
                session.close()
                log('info', f'终端会话已结束: peer={peer}')
            with _sessions_lock:
                _active_sessions = max(0, _active_sessions - 1)

    return terminal_socket

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FAIRY-DESK 内置终端 - 真实 PTY 会话

通过 WebSocket 把一个真实的伪终端（pty）桥接到浏览器端的 xterm.js，
中屏控制台的「终端」标签因此可以运行任意命令，包括 vim、top、claude
这类全屏 TUI 程序。

与旧实现的区别：
  旧：前端 JS 硬编码 5 个命令（help/clear/status/hidrs/claude），其余
      一律返回「命令未找到」；真终端需要用户自己安装并启动 ttyd。
  新：后端 pty.fork() 出真实 shell，双向转发，无需任何外部依赖。

安全模型（终端等于 shell 权限，必须收紧）：
  1. 令牌      - 进程启动时生成随机 token，WebSocket 必须携带才能连接
  2. 来源校验  - 校验 Origin 头，阻止其它网站借用户浏览器连接（CORS 绕过）
  3. 回环限制  - 默认只接受来自 127.0.0.1/::1 的连接，局域网需显式开启
  4. 会话上限  - 限制并发会话数，避免 fork 耗尽资源

仅支持 POSIX（Linux/macOS）。Windows 无 pty 模块，此时终端功能关闭并
明确告知原因，不提供伪装成终端的替代品。
"""

import json
import logging
import os
import secrets
import signal
import struct
import threading
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# POSIX 专有模块，Windows 上不存在
try:
    import fcntl
    import pty
    import termios

    PTY_AVAILABLE = True
    PTY_UNAVAILABLE_REASON = ''
except ImportError:  # pragma: no cover - 仅 Windows 触发
    PTY_AVAILABLE = False
    PTY_UNAVAILABLE_REASON = (
        '当前系统不支持 pty（Windows）。'
        '可在 WSL 中运行 FAIRY-DESK，或安装 ttyd 后通过浏览器访问。'
    )

# 每个连接一次读取的最大字节数
READ_CHUNK = 65536

# 并发会话上限，防止反复开标签页把机器 fork 爆
MAX_SESSIONS = 8

# 本次进程的终端访问令牌，启动时随机生成，不落盘
TERMINAL_TOKEN = secrets.token_urlsafe(32)

# 当前活跃会话数
_active_sessions = 0
_sessions_lock = threading.Lock()

_LOOPBACK = {'127.0.0.1', '::1', 'localhost', '::ffff:127.0.0.1'}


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
    """决定启动哪个 shell：配置 > $SHELL > /bin/bash > /bin/sh"""
    for candidate in (cfg.get('shell'), os.environ.get('SHELL'), '/bin/bash', '/bin/sh'):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def resolve_cwd(cfg):
    """终端的起始目录：配置 > 项目根目录 > 用户主目录"""
    configured = cfg.get('cwd')
    if configured and os.path.isdir(os.path.expanduser(configured)):
        return os.path.expanduser(configured)
    repo_root = Path(__file__).resolve().parent.parent
    if repo_root.is_dir():
        return str(repo_root)
    return os.path.expanduser('~')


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
    if origin in cfg.get('allowed_origins', []):
        return True
    try:
        origin_host = urlsplit(origin).netloc.lower()
    except ValueError:
        return False
    return bool(origin_host) and origin_host == (request.host or '').lower()


def remote_allowed(request, cfg):
    """默认只允许回环地址连接终端；局域网访问需在配置中显式开启"""
    if cfg.get('allow_remote'):
        return True
    return (request.remote_addr or '') in _LOOPBACK


def availability(config):
    """
    汇报终端当前是否可用，不可用时给出具体原因。

    返回 (available: bool, reason: str)
    """
    cfg = _terminal_config(config)
    if not cfg['enabled']:
        return False, '终端已在 config.json 中禁用（terminal.enabled = false）'
    if not PTY_AVAILABLE:
        return False, PTY_UNAVAILABLE_REASON
    if resolve_shell(cfg) is None:
        return False, '未找到可用的 shell（已尝试 $SHELL、/bin/bash、/bin/sh）'
    return True, ''


def _set_winsize(fd, rows, cols):
    """调整伪终端窗口大小，使 TUI 程序能正确重排"""
    try:
        rows = max(1, min(int(rows), 1000))
        cols = max(1, min(int(cols), 1000))
    except (TypeError, ValueError):
        return
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
    except OSError:
        pass


def _spawn(shell, cwd, rows, cols):
    """fork 出一个挂在 pty 上的 shell，返回 (pid, master_fd)"""
    pid, fd = pty.fork()
    if pid == 0:
        # 子进程：这里的任何异常都不能抛回 Flask，必须 _exit
        try:
            os.chdir(cwd)
            os.environ['TERM'] = 'xterm-256color'
            os.environ['COLORTERM'] = 'truecolor'
            os.environ['FAIRY_DESK_TERMINAL'] = '1'
            # 以登录 shell 启动，确保读取用户的 profile（PATH 中才有 claude 等命令）
            os.execvp(shell, [shell, '-l'])
        except Exception:
            os._exit(1)
    _set_winsize(fd, rows, cols)
    return pid, fd


def _terminate(pid, fd):
    """回收子进程与文件描述符，先 SIGHUP 再 SIGKILL"""
    try:
        os.close(fd)
    except OSError:
        pass
    for sig in (signal.SIGHUP, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            break
        except OSError:
            break
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                return
        except ChildProcessError:
            return
    try:
        os.waitpid(pid, 0)
    except (ChildProcessError, OSError):
        pass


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

        # ---- 准入检查：任何一项不过都直接关闭，不给出多余信息 ----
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
        try:
            rows = int(request.args.get('rows', 24))
            cols = int(request.args.get('cols', 80))
        except ValueError:
            rows, cols = 24, 80

        pid = fd = None
        try:
            pid, fd = _spawn(shell, cwd, rows, cols)
            log('info', f'终端会话已建立: pid={pid} shell={shell} cwd={cwd} peer={peer}')

            stop = threading.Event()

            def pump_output():
                """唯一向 ws 写数据的线程，避免并发 send"""
                try:
                    while not stop.is_set():
                        try:
                            data = os.read(fd, READ_CHUNK)
                        except OSError:
                            break
                        if not data:
                            break
                        ws.send(data.decode('utf-8', errors='replace'))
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

            # 主线程只负责读取客户端消息并写入 pty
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
                            os.write(fd, data.encode('utf-8'))
                        except OSError:
                            break
                elif kind == 'resize':
                    _set_winsize(fd, payload.get('rows', 24), payload.get('cols', 80))
        except Exception as exc:
            logger.warning(f'终端会话异常: {exc}')
        finally:
            if pid is not None and fd is not None:
                _terminate(pid, fd)
                log('info', f'终端会话已结束: pid={pid} peer={peer}')
            with _sessions_lock:
                _active_sessions = max(0, _active_sessions - 1)

    return terminal_socket

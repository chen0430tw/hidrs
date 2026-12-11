"""
CCTV 视频源可用性检测。

左屏 CCTV 用 iframe / img 嵌入第三方直播源。源失效时画面只是一片空白，
从界面上完全看不出是"还在加载"还是"这个源已经没了"，只能一个个手动开
浏览器试。本模块在服务端实际请求一次，把真实状态报给设置页。

YouTube 直播有几种常见的失效方式，光看 HTTP 状态码区分不出来：

  - 视频被删除 / 转为私有   → oEmbed 返回 404 / 401
  - 直播结束（录像还挂着）  → 页面正常，但 isLiveNow 为 false
  - 频道禁止站外嵌入        → 页面正常，但 playableInEmbed 为 false，
                              iframe 里永远是黑屏

所以 YouTube 走专门的解析，其余 URL（MJPEG / HLS / 快照图 / 任意网页）
退回通用 HTTP 探测。

另外提供 normalize()：把各种 YouTube 链接统一成可嵌入形式。其中频道链接
会转成 embed/live_stream?channel=<id>，这种地址跟着频道"当前正在直播的
那一路"走，频道重开直播换了 videoId 也不会失效——这是这类监控源反复失
效的主要原因。
"""

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, parse_qs, quote

import requests

logger = logging.getLogger(__name__)

TIMEOUT = 8
MAX_URLS = 32
MAX_WORKERS = 6
# 直播页 HTML 有好几 MB，需要的 ytInitialPlayerResponse 在很靠前的位置
HTML_READ_LIMIT = 768 * 1024

# 用常见桌面浏览器 UA：YouTube 对无 UA / 爬虫 UA 会返回精简页面，
# 里面没有 playabilityStatus，解析不出直播状态。不带任何本机信息。
_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
       '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36')
_HEADERS = {'User-Agent': _UA, 'Accept-Language': 'en-US,en;q=0.9'}

_YT_HOSTS = {
    'youtube.com', 'www.youtube.com', 'm.youtube.com',
    'youtu.be', 'www.youtu.be',
    'youtube-nocookie.com', 'www.youtube-nocookie.com',
}

_VIDEO_ID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')
_CHANNEL_ID_RE = re.compile(r'^UC[A-Za-z0-9_-]{22}$')
_CHANNEL_IN_HTML_RE = re.compile(r'"(?:channelId|externalChannelId)":"(UC[A-Za-z0-9_-]{22})"')

EMBED_VIDEO = 'https://www.youtube.com/embed/{vid}?autoplay=1&mute=1&controls=0'
EMBED_CHANNEL = ('https://www.youtube.com/embed/live_stream'
                 '?channel={cid}&autoplay=1&mute=1&controls=0')


# ------------------------------------------------------------
# URL 解析（纯函数，不联网）
# ------------------------------------------------------------

def parse_youtube(url):
    """
    识别 YouTube 链接。

    返回 (kind, value)：
      ('video',   '<11 位 videoId>')
      ('channel', '<UC 开头的 channelId>')
      ('handle',  '@name' / 'c/name' / 'user/name')   需要联网才能转成 channelId
      (None, None)                                     不是 YouTube 链接
    """
    if not url or not isinstance(url, str):
        return None, None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None, None
    if parts.scheme not in ('http', 'https', ''):
        return None, None
    host = (parts.netloc or '').lower().split(':')[0]
    if host not in _YT_HOSTS:
        return None, None

    segs = [s for s in (parts.path or '').split('/') if s]
    query = parse_qs(parts.query or '')

    # youtu.be/<id>
    if host in ('youtu.be', 'www.youtu.be'):
        if segs and _VIDEO_ID_RE.match(segs[0]):
            return 'video', segs[0]
        return None, None

    # /embed/live_stream?channel=<id>
    if len(segs) >= 2 and segs[0] == 'embed' and segs[1] == 'live_stream':
        cid = (query.get('channel') or [''])[0]
        return ('channel', cid) if _CHANNEL_ID_RE.match(cid) else (None, None)

    # /watch?v=<id>
    if segs[:1] == ['watch']:
        vid = (query.get('v') or [''])[0]
        return ('video', vid) if _VIDEO_ID_RE.match(vid) else (None, None)

    # /embed/<id>、/live/<id>、/shorts/<id>、/v/<id>
    if len(segs) >= 2 and segs[0] in ('embed', 'live', 'shorts', 'v'):
        if _VIDEO_ID_RE.match(segs[1]):
            return 'video', segs[1]
        return None, None

    # /channel/<UC...>
    if len(segs) >= 2 and segs[0] == 'channel' and _CHANNEL_ID_RE.match(segs[1]):
        return 'channel', segs[1]

    # /@handle、/c/name、/user/name —— 需要联网解析
    if segs and segs[0].startswith('@'):
        return 'handle', segs[0]
    if len(segs) >= 2 and segs[0] in ('c', 'user'):
        return 'handle', '/'.join(segs[:2])

    return None, None


def embed_url(kind, value):
    """把解析结果转回可嵌入的 embed 地址"""
    if kind == 'video':
        return EMBED_VIDEO.format(vid=value)
    if kind == 'channel':
        return EMBED_CHANNEL.format(cid=value)
    return None


# ------------------------------------------------------------
# 联网部分
# ------------------------------------------------------------

def _get(url, timeout, stream=False, allow_redirects=True):
    return requests.get(url, headers=_HEADERS, timeout=timeout,
                        stream=stream, allow_redirects=allow_redirects)


def _read_head(resp, limit=HTML_READ_LIMIT):
    """只读开头一段，避免把整个几 MB 的直播页拉下来"""
    chunks, total = [], 0
    for chunk in resp.iter_content(chunk_size=65536, decode_unicode=False):
        if not chunk:
            continue
        chunks.append(chunk)
        total += len(chunk)
        if total >= limit:
            break
    raw = b''.join(chunks)
    return raw.decode(resp.encoding or 'utf-8', errors='replace')


def resolve_handle(handle, timeout=TIMEOUT):
    """把 @handle / c/name / user/name 解析成 channelId，失败返回 None"""
    path = handle if handle.startswith('@') else handle
    url = 'https://www.youtube.com/{0}'.format(path.lstrip('/'))
    resp = _get(url, timeout, stream=True)
    try:
        if resp.status_code >= 400:
            return None
        html = _read_head(resp)
    finally:
        resp.close()
    m = _CHANNEL_IN_HTML_RE.search(html)
    return m.group(1) if m else None


def classify_watch_html(html):
    """
    从 watch 页 HTML 判断播放状态。纯函数，便于离线用样本测试。

    返回 (state, detail)，state ∈ live / ended / video / blocked / dead / unknown
    """
    if not html:
        return 'unknown', '页面内容为空'

    if '"playabilityStatus":{"status":"ERROR"' in html:
        return 'dead', '视频不可播放（已删除或已转为私有）'

    # 禁止站外嵌入时 iframe 里只会是黑屏，必须单独报出来
    if '"playableInEmbed":false' in html:
        return 'blocked', '该视频禁止站外嵌入，iframe 中无法播放'

    if '"isLiveNow":true' in html:
        return 'live', '正在直播'

    # 曾经是直播但已结束：有 liveBroadcastDetails 但 isLiveNow 为 false
    if '"isLiveNow":false' in html or '"liveBroadcastDetails"' in html:
        return 'ended', '直播已结束（页面仍在，但没有实时画面）'

    if '"status":"UNPLAYABLE"' in html or '"status":"LOGIN_REQUIRED"' in html:
        return 'blocked', '需要登录或受地区限制'

    return 'video', '是普通视频，不是直播'


def check_youtube_video(vid, timeout=TIMEOUT):
    result = {'kind': 'youtube-video', 'id': vid}

    # 第一步：oEmbed 判断视频是否还存在，顺带拿标题
    oembed = ('https://www.youtube.com/oembed?url='
              + quote('https://www.youtube.com/watch?v=' + vid, safe='')
              + '&format=json')
    resp = _get(oembed, timeout)
    if resp.status_code == 404:
        result.update(state='dead', detail='视频不存在或已被删除')
        return result
    if resp.status_code == 401:
        result.update(state='dead', detail='视频已设为私有')
        return result
    if resp.status_code >= 400:
        result.update(state='unknown',
                      detail='oEmbed 返回 HTTP {0}'.format(resp.status_code))
        return result

    try:
        meta = resp.json()
        result['title'] = meta.get('title')
        result['author'] = meta.get('author_name')
    except ValueError:
        pass

    # 第二步：看 watch 页判断是不是还在直播、能不能嵌入
    watch = _get('https://www.youtube.com/watch?v=' + vid, timeout, stream=True)
    try:
        if watch.status_code >= 400:
            result.update(state='unknown',
                          detail='watch 页返回 HTTP {0}'.format(watch.status_code))
            return result
        html = _read_head(watch)
    finally:
        watch.close()

    state, detail = classify_watch_html(html)
    result.update(state=state, detail=detail)
    return result


def check_youtube_channel(cid, timeout=TIMEOUT):
    """
    频道形式的 embed（live_stream?channel=）。

    /channel/<id>/live 在频道正在直播时会 302 到具体的 watch 页，
    据此判断当前有没有直播。
    """
    result = {'kind': 'youtube-channel', 'id': cid}
    resp = _get('https://www.youtube.com/channel/{0}/live'.format(cid),
                timeout, stream=True)
    try:
        if resp.status_code == 404:
            result.update(state='dead', detail='频道不存在')
            return result
        if resp.status_code >= 400:
            result.update(state='unknown',
                          detail='HTTP {0}'.format(resp.status_code))
            return result
        final = resp.url or ''
        html = _read_head(resp)
    finally:
        resp.close()

    if 'watch?v=' in final or '"isLiveNow":true' in html:
        state, detail = classify_watch_html(html)
        if state == 'video':       # 跳到了直播页就按直播算
            state, detail = 'live', '正在直播'
        result.update(state=state, detail=detail)
        return result

    result.update(state='ended', detail='频道当前没有在直播')
    return result


def check_generic(url, timeout=TIMEOUT):
    """非 YouTube 源：MJPEG / HLS / 快照图 / 任意网页"""
    result = {'kind': 'generic'}
    resp = _get(url, timeout, stream=True)
    try:
        code = resp.status_code
        ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip()
        result['http_status'] = code
        result['content_type'] = ctype
        if code >= 400:
            result.update(state='dead', detail='HTTP {0}'.format(code))
        else:
            result.update(state='ok',
                          detail='HTTP {0}{1}'.format(code, ' · ' + ctype if ctype else ''))
    finally:
        resp.close()
    return result


def check_url(url, timeout=TIMEOUT):
    """检测单个源，任何异常都收敛成 state=error，不往外抛"""
    entry = {'url': url, 'state': 'error', 'detail': '', 'kind': 'unknown'}
    if not url or not isinstance(url, str) or not url.strip():
        entry['detail'] = 'URL 为空'
        return entry

    url = url.strip()
    scheme = urlsplit(url).scheme.lower()
    if scheme not in ('http', 'https'):
        entry['detail'] = '只支持 http/https，当前是 "{0}"'.format(scheme or '无协议')
        return entry

    try:
        kind, value = parse_youtube(url)
        if kind == 'video':
            entry.update(check_youtube_video(value, timeout))
        elif kind == 'channel':
            entry.update(check_youtube_channel(value, timeout))
        else:
            entry.update(check_generic(url, timeout))
    except requests.Timeout:
        entry.update(state='error', detail='请求超时（{0} 秒）'.format(timeout))
    except requests.RequestException as e:
        entry.update(state='error', detail='网络错误：{0}'.format(e.__class__.__name__))
    except Exception as e:                                  # noqa: BLE001
        logger.warning('检测 %s 失败: %s', url, e)
        entry.update(state='error', detail='检测失败：{0}'.format(e.__class__.__name__))

    entry['url'] = url
    return entry


def check_urls(urls, timeout=TIMEOUT, max_workers=MAX_WORKERS):
    """并发检测多个源，返回顺序与入参一致"""
    urls = list(urls)[:MAX_URLS]
    if not urls:
        return []
    workers = max(1, min(max_workers, len(urls)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda u: check_url(u, timeout), urls))


def normalize(url, timeout=TIMEOUT, allow_network=True):
    """
    把 YouTube 链接统一成可嵌入形式；非 YouTube 链接原样返回。

    返回 (url, note)。note 说明做了什么转换，没转换则为 None。
    """
    if not url or not isinstance(url, str):
        return url, None
    url = url.strip()

    kind, value = parse_youtube(url)
    if kind in ('video', 'channel'):
        converted = embed_url(kind, value)
        if converted == url:
            return url, None
        note = ('已转换为频道直播嵌入地址（跟随该频道当前直播，换场次不会失效）'
                if kind == 'channel' else '已转换为 embed 嵌入地址')
        return converted, note

    if kind == 'handle':
        if not allow_network:
            return url, None
        cid = resolve_handle(value, timeout)
        if cid:
            return (EMBED_CHANNEL.format(cid=cid),
                    '已解析频道 {0} 并转为直播嵌入地址（换场次不会失效）'.format(cid))
        return url, '无法解析该频道，已按原样保存'

    return url, None

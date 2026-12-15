# -*- coding: utf-8 -*-
"""
AI HOT 每日简报生成器
- 拉取 aihot.news /api/v1（旧 /api/public/* 已于 2026-10-31 停服）
- 7d 窗口覆盖拉取后按 publishedAt 收窄到当日 24h 窗口
- 生成 archive/<YYYY-MM-DD>.html 当日简报
- 更新 archive/manifest.json（所有日期倒序索引）
- 重新生成 index.html 目录页（内联 MANIFEST，默认展示最新一期，支持历史切换）
"""
import json, html, datetime, os, subprocess, sys, time, urllib.parse

BASE = os.path.dirname(os.path.abspath(__file__))
ARCHIVE = os.path.join(BASE, 'archive')
MANIFEST = os.path.join(ARCHIVE, 'manifest.json')
SEEN = os.path.join(ARCHIVE, 'seen.json')
INDEX = os.path.join(BASE, 'index.html')

UA = "aihot-api/2.0.0"   # 官方要求：勿伪装浏览器 UA，勿绕过边缘安全规则
API = "https://aihot.news/api/v1/items?mode={mode}&window={window}&limit={limit}"
FETCH_WINDOW = '7d'                    # v1 仅支持 24h/7d：用 7d 覆盖目标 24h 窗口，再按 publishedAt 收窄
PAGE_LIMIT = 100                       # 单页条数
MAX_PAGES = {'selected': 5, 'all': 4}  # 翻页上限，防失控
FETCH_CAP = {'selected': 500, 'all': 400}  # 累计拉取条数上限

CAT_CONFIG = [
    ('ai-models',   '模型发布 / 更新', '#6366f1'),
    ('ai-products', '产品发布 / 更新', '#0ea5e9'),
    ('industry',    '行业动态',       '#f59e0b'),
    ('paper',       '论文研究',       '#10b981'),
    ('tip',         '技巧 / 教程',    '#ec4899'),
    ('opinion',     '观点',           '#a855f7'),
]
OTHER_LABEL = '其他 / 未分类'
OTHER_COLOR = '#71717a'
FALLBACK_THRESHOLD = 5     # 精选不足此数时，回退 mode=all 补充同窗内未精选条目
FALLBACK_MODE = 'all'
FALLBACK_CAP = 30          # 兜底后条目总数上限（按时间倒序截断）

# ── 每日简报页 CSS（抽离为常量，便于热替换且不影响内容）──
REPORT_STYLE = """
  :root {
    --bg:#ffffff; --bg2:#f8fafc; --card:#ffffff; --border:#e7e7ea;
    --text:#18181b; --muted:#52525b; --faint:#a1a1aa; --accent:#6366f1;
    --shadow:0 1px 3px rgba(0,0,0,.06),0 1px 2px rgba(0,0,0,.04);
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg:#0c0c0f; --bg2:#141418; --card:#16161a; --border:#26262c;
      --text:#f4f4f5; --muted:#a1a1aa; --faint:#71717a; --accent:#818cf8;
      --shadow:0 1px 3px rgba(0,0,0,.4);
    }
  }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;
    background:var(--bg); color:var(--text); line-height:1.6; -webkit-font-smoothing:antialiased; padding:32px 16px 64px; }
  .wrap { max-width:860px; margin:0 auto; }
  header { background:var(--bg2); border:1px solid var(--border); border-radius:12px;
    padding:16px 20px; margin-bottom:24px; box-shadow:var(--shadow); }
  header h1 { font-size:18px; font-weight:700; letter-spacing:.3px; }
  header .sub { margin-top:6px; font-size:13px; color:var(--muted); }
  header .win { margin-top:4px; font-size:12px; color:var(--faint); font-family:"SF Mono",ui-monospace,monospace; }
  .sec { margin-bottom:30px; }
  .sec-head { display:flex; align-items:center; gap:10px; margin-bottom:14px; padding-bottom:8px; border-bottom:2px solid var(--border); }
  .badge { width:10px; height:22px; border-radius:4px; display:inline-block; }
  .sec-head h2 { font-size:18px; font-weight:700; flex:1; }
  .sec-count { font-size:13px; color:var(--faint); font-family:"SF Mono",ui-monospace,monospace;
    background:var(--bg2); padding:2px 10px; border-radius:99px; border:1px solid var(--border); }
  .cards { display:flex; flex-direction:column; gap:12px; }
  .card { display:flex; gap:14px; background:var(--card); border:1px solid var(--border); border-radius:12px;
    padding:16px 18px; box-shadow:var(--shadow); transition:transform .15s ease,border-color .15s ease; }
  .card:hover { transform:translateY(-2px); border-color:var(--accent); }
  .num { flex:none; width:30px; height:30px; border-radius:8px; background:var(--bg2); border:1px solid var(--border);
    color:var(--accent); font-weight:700; font-size:14px; display:flex; align-items:center; justify-content:center;
    font-family:"SF Mono",ui-monospace,monospace; }
  .card-body { flex:1; min-width:0; }
  .title { font-size:16px; font-weight:650; color:var(--text); text-decoration:none; line-height:1.45; overflow-wrap:anywhere; }
  .title:hover { color:var(--accent); text-decoration:underline; }
  .meta { margin-top:6px; font-size:12.5px; color:var(--muted); display:flex; align-items:center; gap:7px; flex-wrap:wrap; }
  .source { font-weight:600; }
  .dot { color:var(--faint); }
  .time { color:var(--faint); font-family:"SF Mono",ui-monospace,monospace; }
  .summary { margin-top:8px; font-size:14px; color:var(--muted); overflow-wrap:break-word; }
  footer { margin-top:40px; text-align:center; font-size:12.5px; color:var(--faint); }
  footer a { color:var(--accent); text-decoration:none; }
  footer a:hover { text-decoration:underline; }
  @media (max-width:640px) {
    body { padding:18px 12px 44px; }
    .wrap { max-width:100%; }
    header { padding:13px 15px; margin-bottom:18px; }
    header h1 { font-size:16px; }
    header .sub { font-size:12px; margin-top:5px; }
    header .win { font-size:11px; }
    .sec { margin-bottom:22px; }
    .sec-head { margin-bottom:11px; gap:8px; }
    .badge { width:8px; height:18px; }
    .sec-head h2 { font-size:16px; }
    .sec-count { font-size:12px; padding:2px 8px; }
    .cards { gap:10px; }
    .card { padding:13px 14px; gap:10px; }
    .num { width:24px; height:24px; font-size:12px; border-radius:6px; }
    .title { font-size:15.5px; line-height:1.4; }
    .meta { font-size:12px; gap:6px; margin-top:5px; }
    .summary { font-size:14px; margin-top:6px; }
  }
"""

# ── 归档目录页 CSS ──
INDEX_STYLE = """
  :root {
    --bg:#ffffff; --bg2:#f8fafc; --card:#ffffff; --border:#e7e7ea;
    --text:#18181b; --muted:#52525b; --faint:#a1a1aa; --accent:#6366f1;
    --shadow:0 1px 3px rgba(0,0,0,.06),0 1px 2px rgba(0,0,0,.04);
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg:#0c0c0f; --bg2:#141418; --card:#16161a; --border:#26262c;
      --text:#f4f4f5; --muted:#a1a1aa; --faint:#71717a; --accent:#818cf8;
      --shadow:0 1px 3px rgba(0,0,0,.4);
    }
  }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;
    background:var(--bg); color:var(--text); line-height:1.6; -webkit-font-smoothing:antialiased; padding:24px 16px; }
  .wrap { max-width:1200px; margin:0 auto; }
  header { background:linear-gradient(135deg,var(--accent),#8b5cf6); color:#fff; border-radius:16px;
    padding:22px 26px; margin-bottom:20px; box-shadow:var(--shadow); }
  header h1 { font-size:24px; font-weight:800; }
  header .sub { margin-top:6px; font-size:13.5px; opacity:.92; }
  header .nav { display:flex; gap:16px; margin-top:10px; }
  header .nav a { font-size:13px; color:#fff; text-decoration:none; opacity:.92; }
  header .nav a:hover { text-decoration:underline; opacity:1; }
  main { display:flex; gap:18px; align-items:flex-start; }
  .viewer-wrap { flex:1; min-width:0; }
  iframe { width:100%; height:82vh; border:1px solid var(--border); border-radius:12px; background:var(--card);
    box-shadow:var(--shadow); }
  aside { width:280px; flex:none; background:var(--card); border:1px solid var(--border); border-radius:12px;
    box-shadow:var(--shadow); padding:14px; position:sticky; top:24px; max-height:82vh; overflow:auto; }
  .aside-head { font-size:13px; font-weight:700; color:var(--faint); text-transform:uppercase;
    letter-spacing:.5px; margin-bottom:10px; }
  ul { list-style:none; display:flex; flex-direction:column; gap:4px; }
  li a { display:block; padding:9px 12px; border-radius:8px; text-decoration:none; color:var(--text);
    font-size:14px; border:1px solid transparent; transition:all .12s ease; }
  li a:hover { background:var(--bg2); }
  li a.active { background:var(--accent); color:#fff; font-weight:600; }
  li a .c { float:right; color:var(--faint); font-family:"SF Mono",ui-monospace,monospace; font-size:12px; }
  li a.active .c { color:rgba(255,255,255,.85); }
  li a .t { font-size:11px; color:var(--accent); margin-left:6px; }
  li a.active .t { color:#fff; }
  .picker { display:none; }
  @media (max-width:820px) {
    body { padding:16px 12px; }
    header { padding:16px 18px; }
    header h1 { font-size:20px; }
    main { flex-direction:column; gap:12px; align-items:stretch; }
    .viewer-wrap { order:2; }
    .picker { display:block; order:1; position:sticky; top:0; z-index:20; width:100%;
      padding:11px 38px 11px 14px; font-size:15px; color:var(--text); font-family:inherit;
      background-color:var(--card); border:1px solid var(--border); border-radius:10px;
      box-shadow:var(--shadow); -webkit-appearance:none; appearance:none; cursor:pointer;
      background-image:linear-gradient(45deg,transparent 50%,var(--muted) 50%),linear-gradient(135deg,var(--muted) 50%,transparent 50%);
      background-position:calc(100% - 18px) 50%,calc(100% - 13px) 50%; background-size:5px 5px,5px 5px; background-repeat:no-repeat; }
    aside { display:none; }
    iframe { height:78vh; }
  }
"""

def bj(dtstr):
    if not dtstr:
        return None
    dt = datetime.datetime.fromisoformat(dtstr.replace('Z', '+00:00'))
    return dt.astimezone(datetime.timezone(datetime.timedelta(hours=8)))

def human(dt):
    if dt is None:
        return ''
    now = datetime.datetime.now(datetime.timezone.utc)
    s = (now - dt.astimezone(datetime.timezone.utc)).total_seconds()
    if s < 60:
        return '刚刚'
    if s < 3600:
        return f'{int(s//60)} 分钟前'
    if s < 86400:
        return f'{int(s//3600)} 小时前'
    if s < 172800:
        return f'昨天 {dt.strftime("%H:%M")}'
    return dt.strftime('%m/%d %H:%M')

def pull(mode='selected', retries=2):
    """拉取 aihot v1 接口：window=7d 覆盖 + 客户端按 publishedAt 收窄。
    自动跟随 page.nextCursor 翻页（上限 MAX_PAGES/FETCH_CAP）；
    网络/解析失败时抛出清晰错误而非裸 JSONDecodeError，内置退避重试。"""
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            all_items, cursor, pages = [], None, 0
            while pages < MAX_PAGES.get(mode, 3) and len(all_items) < FETCH_CAP.get(mode, 400):
                url = API.format(mode=mode, window=FETCH_WINDOW, limit=PAGE_LIMIT)
                if cursor:
                    url += '&cursor=' + urllib.parse.quote(cursor)
                proc = subprocess.run(
                    ['curl', '-fsSL', '--compressed', '--connect-timeout', '15', '--max-time', '90',
                     '-H', f'User-Agent: {UA}', url],
                    capture_output=True, text=True, timeout=110)
                if proc.returncode != 0:
                    err = proc.stderr.strip() or '（HTTP/网络错误）'
                    raise RuntimeError(f"curl 退出码 {proc.returncode}：{err}")
                out = (proc.stdout or '').strip()
                if not out:
                    raise ValueError("接口返回空响应体")
                try:
                    data = json.loads(out)
                except json.JSONDecodeError as e:
                    raise ValueError(f"响应非合法 JSON（{e}），前 120 字符：{out[:120]!r}")
                if not isinstance(data, dict) or 'items' not in data or 'page' not in data:
                    raise ValueError(f"响应结构异常：缺少 items/page 字段，前 160 字符：{out[:160]!r}")
                all_items.extend(data.get('items') or [])
                page = data.get('page') or {}
                cursor = page.get('nextCursor')
                pages += 1
                if not page.get('hasMore') or not cursor:
                    break
            return {'items': all_items}
        except Exception as e:
            last_err = e
            if attempt < retries:
                time.sleep(3 * attempt)  # 3s / 6s 退避后重试
                continue
    raise RuntimeError(f"拉取 aihot 失败（mode={mode}，已重试 {retries} 次）：{last_err}")

def render_card(it, n):
    links = it.get('links') or {}
    title = html.escape(it.get('title') or it.get('originalTitle') or '(无标题)')
    url = html.escape(links.get('original') or links.get('aihot') or '#')
    src = it.get('source')
    source = html.escape(src.get('name') if isinstance(src, dict) else (src or '未知来源'))
    summary = html.escape(it.get('summary') or '')
    dt = bj(it.get('publishedAt'))
    rel = human(dt)
    abt = dt.strftime('%Y-%m-%d %H:%M') if dt else ''
    return f'''
        <article class="card">
          <div class="num">{n}</div>
          <div class="card-body">
            <a class="title" href="{url}" target="_blank" rel="noopener noreferrer">{title}</a>
            <div class="meta"><span class="source">{source}</span><span class="dot">·</span><span class="time" title="{abt}">{rel}</span></div>
            <p class="summary">{summary}</p>
          </div>
        </article>'''

def gen_report(items, date_str, win_str='', note=''):
    groups = {k: [] for k, _, _ in CAT_CONFIG}
    other = []
    for it in items:
        cat = it.get('category') or 'other'
        if cat in groups:
            groups[cat].append(it)
        else:
            other.append(it)
    total = len(items)
    gen_time = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y-%m-%d %H:%M')
    counter = 0
    sections = ''
    for key, label, color in CAT_CONFIG:
        lst = groups.get(key, [])
        if not lst:
            continue
        cards = ''
        for it in lst:
            counter += 1
            cards += render_card(it, counter)
        sections += f'''
    <section class="sec">
      <div class="sec-head" style="--c:{color}">
        <span class="badge" style="background:{color}"></span>
        <h2>{label}</h2>
        <span class="sec-count">{len(lst)}</span>
      </div>
      <div class="cards">{cards}</div>
    </section>'''
    if other:
        cards = ''
        for it in other:
            counter += 1
            cards += render_card(it, counter)
        sections += f'''
    <section class="sec">
      <div class="sec-head" style="--c:{OTHER_COLOR}">
        <span class="badge" style="background:{OTHER_COLOR}"></span>
        <h2>{OTHER_LABEL}</h2>
        <span class="sec-count">{len(other)}</span>
      </div>
      <div class="cards">{cards}</div>
    </section>'''
    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>AI HOT 速递 · {date_str}</title>
<style>{REPORT_STYLE}</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>AI HOT 速递 · {date_str}</h1>
    <div class="sub">{win_str} · 共 {total} 条{ (' · ' + note) if note else '' } · 按发布时间倒序</div>
    <div class="win">生成于 {gen_time}</div>
  </header>
  {sections}
  <footer>数据来源 <a href="https://aihot.news" target="_blank" rel="noopener noreferrer">aihot.news</a></footer>
</div>
</body>
</html>'''

def gen_index(manifest):
    data = json.dumps(manifest, ensure_ascii=False)
    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>AI HOT 速递 · 归档</title>
<style>{INDEX_STYLE}</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>🚀 AI HOT 速递 · 归档</h1>
    <div class="sub">每日 AI 资讯精选 · 默认展示最新一期，点击右侧日期查看历史</div>
    <div class="nav">
      <a href="xainews/index.html">X AI 资讯速递</a>
      <a href="Interpret/index.html">深度解读</a>
    </div>
  </header>
  <main>
    <select id="picker" class="picker" aria-label="选择日期"></select>
    <div class="viewer-wrap"><iframe id="viewer" src="" title="简报预览"></iframe></div>
    <aside>
      <div class="aside-head">历史归档</div>
      <ul id="list"></ul>
    </aside>
  </main>
</div>
<script>
const MANIFEST = {data};
const viewer = document.getElementById('viewer');
const list = document.getElementById('list');
const today = new Date().toLocaleDateString('en-CA');
const def = MANIFEST.find(x => x.date === today) || MANIFEST[0];
function setActive(a) {{
  document.querySelectorAll('#list a').forEach(x => x.classList.remove('active'));
  a.classList.add('active');
}}
MANIFEST.forEach(it => {{
  const li = document.createElement('li');
  const a = document.createElement('a');
  a.href = 'archive/' + it.date + '.html';
  a.innerHTML = it.date + (it.date === today ? '<span class="t">· 今天</span>' : '') +
    '<span class="c">' + it.count + '</span>';
  if (it.date === def.date) {{ a.classList.add('active'); viewer.src = a.href; }}
  a.onclick = (e) => {{ e.preventDefault(); viewer.src = a.href; setActive(a); }};
  li.appendChild(a); list.appendChild(li);
}});
const picker = document.getElementById('picker');
MANIFEST.forEach(it => {{
  const o = document.createElement('option');
  o.value = 'archive/' + it.date + '.html';
  o.textContent = it.date + (it.date === today ? ' · 今天' : '') + ' · ' + it.count + ' 条';
  if (it.date === def.date) o.selected = true;
  picker.appendChild(o);
}});
picker.onchange = () => {{ viewer.src = picker.value; }};
</script>
</body>
</html>'''

def load_seen():
    if os.path.exists(SEEN):
        try:
            with open(SEEN, encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_seen(seen):
    with open(SEEN, 'w', encoding='utf-8') as f:
        json.dump(seen, f, ensure_ascii=False, indent=2)

def main():
    os.makedirs(ARCHIVE, exist_ok=True)
    # 可选参数 --date YYYY-MM-DD：回填指定日期（窗口仍按"该日 08:00 截止"计算）
    target = None
    if '--date' in sys.argv:
        i = sys.argv.index('--date') + 1
        if i < len(sys.argv):
            try:
                target = datetime.datetime.strptime(sys.argv[i], '%Y-%m-%d').date()
            except ValueError:
                sys.stderr.write(f"[ai-hot] 非法 --date 参数：{sys.argv[i]}\n")
                sys.exit(2)
    bj_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    if target:
        # 以指定日期的 08:00 作为窗口终点（北京时间）
        end_bj = bj_now.replace(year=target.year, month=target.month, day=target.day,
                                hour=8, minute=0, second=0, microsecond=0)
    else:
        end_bj = bj_now.replace(hour=8, minute=0, second=0, microsecond=0)
    date_str = end_bj.strftime('%Y-%m-%d')
    # 固定窗口：窗口终点当日 08:00 ~ 前一日 08:00（北京时间）
    start_bj = end_bj - datetime.timedelta(hours=24)
    try:
        data = pull('selected')
    except Exception as e:
        sys.stderr.write(f"[ai-hot] 生成中止：{e}\n")
        sys.exit(2)
    min_dt = datetime.datetime.min.replace(tzinfo=start_bj.tzinfo)
    def in_window(it):
        return start_bj <= (bj(it.get('publishedAt')) or min_dt) < end_bj
    # 客户端兜底：严格落在窗口内
    core = [it for it in data.get('items', []) if in_window(it)]
    # 按发布时间倒序
    core.sort(key=lambda it: bj(it.get('publishedAt')) or min_dt, reverse=True)
    selected_n = len(core)
    items = core
    note = ''
    # 阈值兜底：精选不足时回退 mode=all，补充同窗内未精选条目
    if len(core) < FALLBACK_THRESHOLD:
        try:
            fb = pull(FALLBACK_MODE)
        except Exception:
            fb = {'items': []}
        merged = list(core)
        seen_ids = {it.get('id') or it.get('url') for it in core}
        for it in fb.get('items', []):
            if not in_window(it):
                continue
            kid = it.get('id') or it.get('url') or ''
            if not kid or kid in seen_ids:
                continue
            merged.append(it)
            seen_ids.add(kid)
        merged.sort(key=lambda it: bj(it.get('publishedAt')) or min_dt, reverse=True)
        if len(merged) > FALLBACK_CAP:
            merged = merged[:FALLBACK_CAP]
        if len(merged) > len(core):
            items = merged
            note = f"精选 {selected_n} 条 · 兜底补充 {len(merged) - len(core)} 条"
    # 跨天去重：仅与「此前各日期」已收录的 id 比对（当前日期不去重自己，保证可重跑幂等）
    seen = load_seen()
    prev_seen = set()
    for d, ids in seen.items():
        if d != date_str:
            prev_seen.update(ids)
    kept, local = [], set()
    for it in items:
        kid = it.get('id') or it.get('url') or ''
        if not kid or kid in prev_seen or kid in local:
            continue
        kept.append(it)
        local.add(kid)
    items = kept
    win_str = f'北京时间 {start_bj.strftime("%Y-%m-%d")} 08:00 – {end_bj.strftime("%Y-%m-%d")} 08:00 精选'
    if not items:
        print(f"SKIP date={date_str} items=0（窗口内无内容，跳过生成与推送）")
        sys.exit(0)
    with open(os.path.join(ARCHIVE, f'{date_str}.html'), 'w', encoding='utf-8') as f:
        f.write(gen_report(items, date_str, win_str, note))
    # 记录当日去重指纹
    seen[date_str] = list(local)
    save_seen(seen)
    m = []
    if os.path.exists(MANIFEST):
        with open(MANIFEST, encoding='utf-8') as f:
            m = json.load(f)
    m = [x for x in m if x['date'] != date_str]
    m.append({'date': date_str, 'count': len(items), 'title': f'AI HOT 速递 · {date_str}'})
    m.sort(key=lambda x: x['date'], reverse=True)
    with open(MANIFEST, 'w', encoding='utf-8') as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    with open(INDEX, 'w', encoding='utf-8') as f:
        f.write(gen_index(m))
    print(f"OK date={date_str} items={len(items)} archive_total={len(m)}")

if __name__ == '__main__':
    main()

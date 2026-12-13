"""Lightweight, zero-JS Kobo Clara BW (1072x1448 E-Ink) web interface for Kitaplığım."""
import hashlib
import json
import math
import re
import secrets
import unicodedata
from pathlib import Path
from urllib.parse import urlencode

from flask import Blueprint, abort, redirect, render_template_string, request, send_file, url_for

from kobo_eink import (
    COVER_STYLES,
    THUMB_H,
    THUMB_W,
    cache_fingerprint,
    find_kepubify,
    get_best_cover_bytes,
    prepare_kobo_book,
    render_cover_png,
)

ID_RE = re.compile(r'^[a-f0-9]{64}$')
STATUS_LABELS = {
    'reading': 'Okuyorum',
    'want': 'Okuyacağım',
    'read': 'Okudum',
}
PER_PAGE = 12

BASE_CSS = """
body {
  margin: 0;
  padding: 12px 14px 28px 14px;
  font-family: Georgia, "Times New Roman", serif;
  background: {{ bg }};
  color: {{ fg }};
  -webkit-text-size-adjust: 100%;
}
a { color: {{ fg }}; text-decoration: none; }
.topbar {
  border-bottom: 2px solid {{ border }};
  padding-bottom: 10px;
  margin-bottom: 12px;
}
.topbar-table { width: 100%; border-collapse: collapse; }
.topbar-table td { vertical-align: middle; }
.eyebrow {
  font-family: sans-serif;
  font-size: 11px;
  letter-spacing: 1px;
  text-transform: uppercase;
  color: {{ muted }};
  margin: 0 0 2px 0;
}
h1 {
  font-size: 26px;
  margin: 0 0 4px 0;
  line-height: 1.15;
}
.subtitle {
  font-family: sans-serif;
  font-size: 12px;
  color: {{ muted }};
  margin: 0;
}
.stats-cell { text-align: right; white-space: nowrap; }
.stat-num { font-size: 20px; font-weight: bold; }
.stat-lbl { font-family: sans-serif; font-size: 12px; color: {{ muted }}; margin-right: 10px; }
.top-links { margin-top: 6px; font-family: sans-serif; font-size: 12px; }
.pill {
  display: inline-block;
  padding: 5px 10px;
  border: 1px solid {{ border }};
  border-radius: 4px;
  font-family: sans-serif;
  font-size: 12px;
  margin-left: 4px;
  background: {{ card_bg }};
  color: {{ fg }};
}
.featured {
  border: 2px solid {{ border }};
  background: {{ card_bg }};
  padding: 10px;
  margin-bottom: 12px;
}
.featured-table { width: 100%; border-collapse: collapse; }
.featured-table td { vertical-align: middle; }
.featured-cover {
  width: 68px;
  height: 92px;
  border: 1px solid {{ border }};
  display: block;
}
.featured-info { padding: 0 12px; }
.featured-title { font-size: 17px; font-weight: bold; margin: 2px 0; }
.featured-author { font-family: sans-serif; font-size: 13px; color: {{ muted }}; margin: 0; }
.tabs { margin-bottom: 10px; font-family: sans-serif; font-size: 13px; }
.tab {
  display: inline-block;
  padding: 6px 11px;
  border: 1px solid {{ border }};
  margin: 0 4px 6px 0;
  background: {{ card_bg }};
  color: {{ fg }};
}
.tab.active {
  background: {{ fg }};
  color: {{ bg }};
  font-weight: bold;
}
.filters {
  border: 1px solid {{ border }};
  background: {{ card_bg }};
  padding: 9px;
  margin-bottom: 14px;
  font-family: sans-serif;
  font-size: 13px;
}
.filters-row { margin-bottom: 7px; }
.filters-row:last-child { margin-bottom: 0; }
.filters input[type="text"], .filters select {
  font-size: 14px;
  padding: 6px 8px;
  border: 1px solid {{ border }};
  background: {{ bg }};
  color: {{ fg }};
  margin-right: 6px;
  margin-bottom: 4px;
}
.filters input[type="text"] { width: 220px; }
.btn {
  display: inline-block;
  font-family: sans-serif;
  font-size: 13px;
  font-weight: bold;
  padding: 7px 14px;
  border: 2px solid {{ fg }};
  background: {{ fg }};
  color: {{ bg }};
  cursor: pointer;
}
.grid {
  width: 100%;
  border-collapse: separate;
  border-spacing: 8px 12px;
  table-layout: fixed;
}
.book-cell {
  width: 33.33%;
  vertical-align: top;
  border: 1px solid {{ border }};
  background: {{ card_bg }};
  padding: 8px;
}
.book-cell.empty-cell {
  border: none;
  background: transparent;
}
.cover-wrap {
  text-align: center;
  margin-bottom: 6px;
}
.cover-img {
  width: 100%;
  max-width: 175px;
  height: auto;
  border: 1px solid {{ border }};
  display: block;
  margin: 0 auto;
}
.cover-placeholder {
  width: 100%;
  max-width: 175px;
  height: 220px;
  margin: 0 auto;
  border: 1px solid {{ border }};
  background: {{ bg }};
  padding: 14px 8px;
  box-sizing: border-box;
  text-align: center;
}
.cover-placeholder-title {
  font-size: 15px;
  font-weight: bold;
  margin-top: 32px;
}
.book-title {
  font-size: 14px;
  font-weight: bold;
  line-height: 1.25;
  margin: 0 0 3px 0;
  word-wrap: break-word;
}
.book-author {
  font-family: sans-serif;
  font-size: 12px;
  color: {{ muted }};
  margin: 0 0 6px 0;
  word-wrap: break-word;
}
.book-meta {
  width: 100%;
  border-collapse: collapse;
  font-family: sans-serif;
  font-size: 11px;
  color: {{ muted }};
  margin-bottom: 7px;
}
.book-meta td:last-child { text-align: right; }
.dl-btn {
  display: block;
  text-align: center;
  font-family: sans-serif;
  font-size: 12px;
  font-weight: bold;
  padding: 7px 4px;
  border: 1px solid {{ fg }};
  background: {{ fg }};
  color: {{ bg }};
}
.no-file {
  display: block;
  text-align: center;
  font-family: sans-serif;
  font-size: 11px;
  padding: 6px 4px;
  border: 1px dashed {{ border }};
  color: {{ muted }};
}
.pager {
  text-align: center;
  margin-top: 14px;
  font-family: sans-serif;
  font-size: 14px;
}
.pager .pill {
  padding: 8px 14px;
  font-size: 14px;
  margin: 0 6px;
}
.profile-card {
  display: block;
  border: 2px solid {{ border }};
  background: {{ card_bg }};
  padding: 16px;
  margin-bottom: 12px;
  font-size: 20px;
  font-weight: bold;
}
.empty-msg {
  text-align: center;
  padding: 32px 12px;
  border: 1px dashed {{ border }};
  font-family: sans-serif;
  font-size: 15px;
  color: {{ muted }};
}
"""

PROFILES_TEMPLATE = """<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kitaplığım — Kobo Clara BW</title>
<style>""" + BASE_CSS + """</style>
</head>
<body>
  <div class="topbar">
    <p class="eyebrow">KOBO CLARA BW · 1072×1448 E-INK</p>
    <h1>Kitaplığım</h1>
    <p class="subtitle">Bağlanmak istediğin profili seç.</p>
  </div>
  {% if profiles %}
    {% for p in profiles %}
      <a class="profile-card" href="{{ url_for('kobo.library', uid=p.id) }}">
        {{ p.username }}
        <span style="float:right;font-family:sans-serif;font-size:14px;font-weight:normal;">Aç &rarr;</span>
      </a>
    {% endfor %}
  {% else %}
    <div class="empty-msg">Henüz profil eklenmemiş. Sunucuda <code>manage.py add-user</code> ile profil ekle.</div>
  {% endif %}
</body>
</html>
"""

LIBRARY_TEMPLATE = """<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ user.username }} — Kobo Kitaplığım</title>
<style>""" + BASE_CSS + """</style>
</head>
<body>
  <div class="topbar">
    <table class="topbar-table">
      <tr>
        <td>
          <p class="eyebrow">KOBO CLARA BW · 1072×1448 E-INK</p>
          <h1>{{ user.username }}</h1>
          <p class="subtitle">
            Kapak: {{ style_label }} &middot;
            {% if kepub_enabled %}KEPUB (kepubify) aktif{% else %}EPUB modu{% endif %}
          </p>
        </td>
        <td class="stats-cell">
          <div>
            <span class="stat-num">{{ total_books }}</span><span class="stat-lbl">kitap</span>
            <span class="stat-num">{{ read_books }}</span><span class="stat-lbl">okundu</span>
          </div>
          <div class="top-links">
            <a class="pill" href="{{ theme_toggle_url }}">{% if theme == 'dark' %}Açık Tema{% else %}Koyu Tema{% endif %}</a>
            {% if profile_count > 1 %}
              <a class="pill" href="{{ url_for('kobo.index') }}">Profil</a>
            {% endif %}
          </div>
        </td>
      </tr>
    </table>
  </div>

  {% if featured %}
  <div class="featured">
    <table class="featured-table">
      <tr>
        <td style="width:72px;">
          {% if featured.has_cover %}
            <img class="featured-cover" src="{{ featured.thumb_url }}" alt="">
          {% else %}
            <div class="featured-cover" style="text-align:center;font-size:10px;padding-top:34px;box-sizing:border-box;">KAPAK YOK</div>
          {% endif %}
        </td>
        <td class="featured-info">
          <div class="eyebrow">ŞU AN OKUNAN</div>
          <div class="featured-title">{{ featured.title }}</div>
          <p class="featured-author">{{ featured.author or 'Yazar belirtilmemiş' }} &middot; {{ featured.format }}</p>
        </td>
        <td style="text-align:right;white-space:nowrap;">
          {% if featured.download_url %}
            <a class="btn" href="{{ featured.download_url }}">Kobo'ya İndir</a>
          {% else %}
            <span class="no-file">Dosya yok</span>
          {% endif %}
        </td>
      </tr>
    </table>
  </div>
  {% endif %}

  <div class="tabs">
    <a class="tab {% if shelf == 'all' %}active{% endif %}" href="{{ shelf_urls.all }}">Tümü ({{ counts.all }})</a>
    <a class="tab {% if shelf == 'reading' %}active{% endif %}" href="{{ shelf_urls.reading }}">Okuyorum ({{ counts.reading }})</a>
    <a class="tab {% if shelf == 'want' %}active{% endif %}" href="{{ shelf_urls.want }}">Okuyacağım ({{ counts.want }})</a>
    <a class="tab {% if shelf == 'read' %}active{% endif %}" href="{{ shelf_urls.read }}">Okudum ({{ counts.read }})</a>
  </div>

  <form class="filters" method="get" action="{{ url_for('kobo.library', uid=user.id) }}">
    <input type="hidden" name="shelf" value="{{ shelf }}">
    <input type="hidden" name="theme" value="{{ theme }}">
    <div class="filters-row">
      <input type="text" name="q" value="{{ q }}" placeholder="Kitap veya yazar ara...">
      <select name="genre">
        <option value="">Tüm türler</option>
        {% for g in genres %}
          <option value="{{ g }}" {% if g == genre %}selected{% endif %}>{{ g }}</option>
        {% endfor %}
      </select>
      <select name="sort">
        <option value="new" {% if sort == 'new' %}selected{% endif %}>Son eklenen</option>
        <option value="title" {% if sort == 'title' %}selected{% endif %}>Kitap adı A–Z</option>
        <option value="author" {% if sort == 'author' %}selected{% endif %}>Yazara göre</option>
        <option value="rating" {% if sort == 'rating' %}selected{% endif %}>En yüksek puan</option>
      </select>
    </div>
    <div class="filters-row">
      Kapak:
      <select name="style">
        {% for key, label in cover_styles.items() %}
          <option value="{{ key }}" {% if key == style %}selected{% endif %}>{{ label }}</option>
        {% endfor %}
      </select>
      Biçim:
      <select name="fmt">
        {% if kepub_enabled %}
          <option value="kepub" {% if fmt == 'kepub' %}selected{% endif %}>KEPUB (Önerilen)</option>
        {% endif %}
        <option value="epub" {% if fmt == 'epub' %}selected{% endif %}>EPUB</option>
      </select>
      <button class="btn" type="submit">Uygula</button>
    </div>
  </form>

  {% if rows %}
  <table class="grid">
    {% for row in rows %}
    <tr>
      {% for b in row %}
        {% if b %}
        <td class="book-cell">
          <div class="cover-wrap">
            {% if b.download_url %}<a href="{{ b.download_url }}">{% endif %}
            {% if b.has_cover %}
              <img class="cover-img" src="{{ b.thumb_url }}" alt="{{ b.title }}">
            {% else %}
              <div class="cover-placeholder">
                <div class="eyebrow">{{ b.format }}</div>
                <div class="cover-placeholder-title">{{ b.title }}</div>
              </div>
            {% endif %}
            {% if b.download_url %}</a>{% endif %}
          </div>
          <div class="book-title">{{ b.title }}</div>
          <div class="book-author">{{ b.author or 'Yazar belirtilmemiş' }}</div>
          <table class="book-meta">
            <tr>
              <td>{{ b.format }}</td>
              <td>{{ b.status_label }}</td>
            </tr>
          </table>
          {% if b.download_url %}
            <a class="dl-btn" href="{{ b.download_url }}">{{ b.download_label }}</a>
          {% else %}
            <span class="no-file">Dosya yok</span>
          {% endif %}
        </td>
        {% else %}
        <td class="book-cell empty-cell"></td>
        {% endif %}
      {% endfor %}
    </tr>
    {% endfor %}
  </table>
  {% else %}
  <div class="empty-msg">Bu filtreye uyan kitap bulunamadı.</div>
  {% endif %}

  {% if total_pages > 1 %}
  <div class="pager">
    {% if prev_url %}<a class="pill" href="{{ prev_url }}">&larr; Önceki</a>{% endif %}
    <span>Sayfa {{ page }} / {{ total_pages }}</span>
    {% if next_url %}<a class="pill" href="{{ next_url }}">Sonraki &rarr;</a>{% endif %}
  </div>
  {% endif %}
</body>
</html>
"""


def _safe_download_name(book: dict, as_kepub: bool) -> str:
    raw_name = (book.get('filename') or book.get('title') or 'kitap').strip()
    base = Path(raw_name).name
    # Strip known ebook extensions
    lower = base.lower()
    for ext in ('.kepub.epub', '.epub', '.pdf'):
        if lower.endswith(ext):
            base = base[:-len(ext)]
            break
    # Keep letters, digits, spaces, dashes, underscores
    base = unicodedata.normalize('NFC', base)
    base = re.sub(r'[\\/:*?"<>|]+', '_', base).strip(' ._')
    if not base:
        base = 'kitap'
    if len(base) > 90:
        base = base[:90].rstrip(' ._')
    if book.get('format') == 'PDF':
        return f'{base}.pdf'
    return f'{base}.kepub.epub' if as_kepub else f'{base}.epub'


def _theme_vars(theme: str) -> dict:
    if theme == 'dark':
        return {
            'bg': '#111111',
            'fg': '#f2f2f2',
            'card_bg': '#1c1c1c',
            'border': '#666666',
            'muted': '#bbbbbb',
        }
    return {
        'bg': '#ffffff',
        'fg': '#000000',
        'card_bg': '#f7f7f7',
        'border': '#444444',
        'muted': '#444444',
    }


def _page_url(uid: str, **params) -> str:
    clean = {k: v for k, v in params.items() if v not in (None, '', 1 if k == 'page' else None)}
    qs = urlencode(clean)
    base = url_for('kobo.library', uid=uid)
    return f'{base}?{qs}' if qs else base


def create_kobo_blueprint(connect_fn, data_dir: Path) -> Blueprint:
    bp = Blueprint('kobo', __name__, url_prefix='/kobo')

    @bp.get('')
    @bp.get('/')
    def index():
        with connect_fn() as c:
            rows = c.execute('SELECT id, username FROM users ORDER BY username COLLATE NOCASE').fetchall()
        profiles = [dict(r) for r in rows]
        if len(profiles) == 1:
            return redirect(url_for('kobo.library', uid=profiles[0]['id']))
        return render_template_string(PROFILES_TEMPLATE, profiles=profiles, **_theme_vars('light'))

    @bp.get('/<uid>')
    def library(uid):
        with connect_fn() as c:
            user = c.execute('SELECT id, username FROM users WHERE id=?', (uid,)).fetchone()
            if not user:
                abort(404)
            profile_count = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            rec_rows = c.execute('SELECT id, data FROM records WHERE uid=? AND deleted=0', (uid,)).fetchall()

        kepub_enabled = bool(find_kepubify())
        shelf = request.args.get('shelf', 'all')
        if shelf not in ('all', 'reading', 'want', 'read'):
            shelf = 'all'
        q = request.args.get('q', '').strip()
        genre = request.args.get('genre', '').strip()
        sort = request.args.get('sort', 'new')
        if sort not in ('new', 'title', 'author', 'rating'):
            sort = 'new'
        style = request.args.get('style', 'aydinlik_detay')
        if style not in COVER_STYLES:
            style = 'aydinlik_detay'
        fmt = request.args.get('fmt', 'kepub' if kepub_enabled else 'epub')
        if fmt not in ('kepub', 'epub') or (fmt == 'kepub' and not kepub_enabled):
            fmt = 'epub'
        theme = 'dark' if request.args.get('theme') == 'dark' else 'light'
        try:
            page = max(1, int(request.args.get('page', '1')))
        except ValueError:
            page = 1

        prefs = {}
        all_books = []
        genres_set = set()
        for r in rec_rows:
            data = json.loads(r['data'])
            if r['id'] == 'settings':
                prefs = data
                continue
            bid = r['id']
            book_path = data_dir / 'files' / uid / bid
            has_file = data.get('format') in ('EPUB', 'PDF') and book_path.is_file()
            cover_str = data.get('cover') or ''
            has_cover = bool(cover_str.startswith('data:image/') and 'svg' not in cover_str[:32].lower())
            cover_ver = hashlib.md5(cover_str[:256].encode('utf-8', errors='ignore')).hexdigest()[:8] if has_cover else ''
            as_kepub = fmt == 'kepub' and data.get('format') == 'EPUB'
            dl_name = _safe_download_name(data, as_kepub=as_kepub)
            dl_url = None
            dl_label = ''
            if has_file:
                dl_qs = urlencode({'style': style, 'fmt': 'kepub' if as_kepub else 'epub'})
                dl_url = f"{url_for('kobo.download_book', uid=uid, bid=bid, filename=dl_name)}?{dl_qs}"
                if data.get('format') == 'PDF':
                    dl_label = 'PDF İndir'
                else:
                    dl_label = 'KEPUB İndir' if as_kepub else 'EPUB İndir'

            thumb_url = None
            if has_cover or (has_file and data.get('format') == 'EPUB'):
                thumb_url = f"{url_for('kobo.book_cover', uid=uid, bid=bid)}?{urlencode({'style': style, 'v': cover_ver})}"
                has_cover = True

            g_val = (data.get('genre') or '').strip()
            if g_val:
                genres_set.add(g_val)

            all_books.append({
                'id': bid,
                'title': data.get('title') or 'İsimsiz kitap',
                'author': data.get('author') or '',
                'genre': g_val,
                'format': data.get('format') or 'Manuel',
                'status': data.get('status') or 'want',
                'status_label': STATUS_LABELS.get(data.get('status') or 'want', 'Okuyacağım'),
                'rating': float(data.get('rating') or 0),
                'added': float(data.get('added') or 0),
                'has_file': has_file,
                'has_cover': has_cover,
                'thumb_url': thumb_url,
                'download_url': dl_url,
                'download_label': dl_label,
            })

        counts = {
            'all': len(all_books),
            'reading': sum(1 for b in all_books if b['status'] == 'reading'),
            'want': sum(1 for b in all_books if b['status'] == 'want'),
            'read': sum(1 for b in all_books if b['status'] == 'read'),
        }

        featured_id = prefs.get('featuredBookId')
        featured = next((b for b in all_books if b['id'] == featured_id), None)
        if not featured:
            reading_books = [b for b in all_books if b['status'] == 'reading']
            if reading_books:
                featured = max(reading_books, key=lambda b: b['added'])

        filtered = all_books
        if shelf != 'all':
            filtered = [b for b in filtered if b['status'] == shelf]
        if genre:
            filtered = [b for b in filtered if b['genre'].casefold() == genre.casefold()]
        if q:
            ql = q.casefold()
            filtered = [b for b in filtered if ql in b['title'].casefold() or ql in b['author'].casefold()]

        if sort == 'title':
            filtered.sort(key=lambda b: b['title'].casefold())
        elif sort == 'author':
            filtered.sort(key=lambda b: (b['author'].casefold() or 'zzz', b['title'].casefold()))
        elif sort == 'rating':
            filtered.sort(key=lambda b: (-b['rating'], -b['added']))
        else:
            filtered.sort(key=lambda b: -b['added'])

        total_filtered = len(filtered)
        total_pages = max(1, math.ceil(total_filtered / PER_PAGE))
        if page > total_pages:
            page = total_pages
        start = (page - 1) * PER_PAGE
        page_books = filtered[start : start + PER_PAGE]

        rows = []
        for i in range(0, len(page_books), 3):
            chunk = page_books[i : i + 3]
            while len(chunk) < 3:
                chunk.append(None)
            rows.append(chunk)

        common = {'q': q, 'genre': genre, 'sort': sort, 'style': style, 'fmt': fmt, 'theme': theme}
        shelf_urls = {s: _page_url(uid, shelf=s, **common) for s in ('all', 'reading', 'want', 'read')}
        prev_url = _page_url(uid, shelf=shelf, page=page - 1, **common) if page > 1 else None
        next_url = _page_url(uid, shelf=shelf, page=page + 1, **common) if page < total_pages else None
        theme_toggle_url = _page_url(
            uid,
            shelf=shelf,
            q=q,
            genre=genre,
            sort=sort,
            style=style,
            fmt=fmt,
            theme='light' if theme == 'dark' else 'dark',
            page=page,
        )

        return render_template_string(
            LIBRARY_TEMPLATE,
            user=dict(user),
            profile_count=profile_count,
            total_books=counts['all'],
            read_books=counts['read'],
            counts=counts,
            featured=featured,
            shelf=shelf,
            shelf_urls=shelf_urls,
            q=q,
            genre=genre,
            genres=sorted(genres_set, key=str.casefold),
            sort=sort,
            style=style,
            style_label=COVER_STYLES[style],
            cover_styles=COVER_STYLES,
            fmt=fmt,
            kepub_enabled=kepub_enabled,
            theme=theme,
            theme_toggle_url=theme_toggle_url,
            rows=rows,
            page=page,
            total_pages=total_pages,
            prev_url=prev_url,
            next_url=next_url,
            **_theme_vars(theme),
        )

    @bp.get('/cover/<uid>/<bid>.png')
    def book_cover(uid, bid):
        if not ID_RE.fullmatch(bid):
            abort(404)
        style = request.args.get('style', 'aydinlik_detay')
        if style not in COVER_STYLES:
            style = 'aydinlik_detay'

        with connect_fn() as c:
            row = c.execute('SELECT data FROM records WHERE uid=? AND id=? AND deleted=0', (uid, bid)).fetchone()
        if not row:
            abort(404)

        metadata = json.loads(row['data'])
        book_path = data_dir / 'files' / uid / bid
        cover_bytes = get_best_cover_bytes(metadata, book_path)
        if not cover_bytes:
            abort(404)

        fp = cache_fingerprint(bid, style, False, cover_bytes)
        thumb_path = data_dir / 'kobo_cache' / 'thumbs' / f'{fp}.png'
        if not thumb_path.is_file():
            thumb_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                png_bytes = render_cover_png(cover_bytes, style=style, target_w=THUMB_W, target_h=THUMB_H)
            except Exception:
                abort(404)
            tmp = thumb_path.with_name(f'{thumb_path.name}.{secrets.token_hex(6)}.tmp')
            try:
                tmp.write_bytes(png_bytes)
                tmp.replace(thumb_path)
            finally:
                tmp.unlink(missing_ok=True)

        resp = send_file(thumb_path, mimetype='image/png')
        resp.headers['Cache-Control'] = 'public, max-age=86400'
        return resp

    @bp.get('/download/<uid>/<bid>/<path:filename>')
    def download_book(uid, bid, filename):
        if not ID_RE.fullmatch(bid):
            abort(404)
        style = request.args.get('style', 'aydinlik_detay')
        if style not in COVER_STYLES:
            style = 'aydinlik_detay'
        want_kepub = request.args.get('fmt', 'kepub') == 'kepub'

        with connect_fn() as c:
            row = c.execute('SELECT data FROM records WHERE uid=? AND id=? AND deleted=0', (uid, bid)).fetchone()
        if not row:
            abort(404)

        metadata = json.loads(row['data'])
        book_path = data_dir / 'files' / uid / bid
        if not book_path.is_file() or metadata.get('format') == 'Manuel':
            abort(404)

        if metadata.get('format') == 'PDF':
            dl_name = _safe_download_name(metadata, as_kepub=False)
            return send_file(book_path, mimetype='application/pdf', as_attachment=True, download_name=dl_name)

        cover_bytes = get_best_cover_bytes(metadata, book_path)
        kepub_possible = bool(want_kepub and find_kepubify())
        fp = cache_fingerprint(bid, style, kepub_possible, cover_bytes)
        ext = '.kepub.epub' if kepub_possible else '.epub'
        cache_path = data_dir / 'kobo_cache' / 'books' / f'{fp}{ext}'

        final_path, is_kepub = prepare_kobo_book(
            epub_path=book_path,
            cover_bytes=cover_bytes,
            cache_path=cache_path,
            style=style,
            as_kepub=want_kepub,
        )
        dl_name = _safe_download_name(metadata, as_kepub=is_kepub)
        return send_file(final_path, mimetype='application/epub+zip', as_attachment=True, download_name=dl_name)

    return bp

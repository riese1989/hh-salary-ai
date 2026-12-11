import html
import json
from datetime import datetime

from .model import ScoreResult, Vacancy
from .statuses import DEFAULT_STATUS, STATUSES, status_color, status_label

MAX_MSG = 4000


def _esc(s: str) -> str:
    return html.escape(str(s or ""))


def _fmt_salary(v: Vacancy) -> str:
    t = v.salary_text()
    if not t:
        return "ЗП не указана"
    cur = v.currency or ""
    return f"{t} {cur}".strip()


def _vacancy_block(v: Vacancy, s: ScoreResult) -> str:
    meta = []
    sal = _fmt_salary(v)
    if sal:
        meta.append(sal)
    if v.location:
        meta.append(v.location)
    if v.remote:
        meta.append("удалённо")
    line = f"<b>{s.score}</b> — <a href=\"{_esc(v.url)}\">{_esc(v.title)}</a> @ {_esc(v.company)}"
    if meta:
        line += f"\n    {_esc(' · '.join(meta))}"
    if s.reasons:
        line += f"\n    {_esc('; '.join(s.reasons))}"
    return line


def build_report(
    scored: list[tuple[Vacancy, ScoreResult]],
    hidden: list[tuple[Vacancy, ScoreResult]],
    stats: dict,
) -> str:
    parts: list[str] = []
    header = (
        f"<b>Поиск вакансий — {datetime.now().strftime('%d.%m.%Y %H:%M')}</b>\n"
        f"Найдено: {stats['found']} · После фильтров: {stats['after_filters']} · "
        f"Скрыто (мусор): {stats['hidden']} · В отчёте: {len(scored)}"
    )
    parts.append(header)

    if not scored:
        parts.append("Нет новых подходящих вакансий.")
        return "\n\n".join(parts)

    parts.append("")
    for v, s in scored:
        parts.append(_vacancy_block(v, s))

    return "\n".join(parts)


def split_messages(text: str, limit: int = MAX_MSG) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    for block in text.split("\n"):
        block += "\n"
        if not chunks or len(chunks[-1]) + len(block) > limit:
            chunks.append(block)
        else:
            chunks[-1] += block
    return chunks


def _fmt_date(v: Vacancy) -> str:
    if v.published_at:
        return v.published_at.strftime("%d.%m.%Y")
    return "—"


def _fmt_estimate(s: ScoreResult) -> str:
    if s.estimated_salary:
        return f"{int(s.estimated_salary):,}".replace(",", " ")
    return "—"


def _fmt_format(v: Vacancy) -> str:
    parts = []
    if v.remote:
        parts.append("удалённо")
    elif v.schedule:
        parts.append(v.schedule)
    if v.location:
        parts.append(v.location)
    return ", ".join(parts) or "—"


def _status_badge(key: str) -> str:
    key = key or DEFAULT_STATUS
    color = status_color(key)
    return (
        f'<span class="badge-status" style="color:{color};background:{color}22;'
        f'border-color:{color}44;">{_esc(status_label(key))}</span>'
    )


def _fmt_status_date(s: str) -> str:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).strftime("%d.%m.%Y %H:%M")
        except ValueError:
            continue
    return s or "—"


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Отчёт по вакансиям</title>
<style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; margin: 24px; color: #222; background: #f5f6f8; }}
h1 {{ font-size: 22px; margin-bottom: 4px; }}
h2 {{ font-size: 17px; margin: 24px 0 8px; }}
.meta {{ color: #666; margin-bottom: 16px; font-size: 14px; }}
table {{ border-collapse: collapse; width: 100%; background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.12); }}
th, td {{ border: 1px solid #e2e4e8; padding: 8px 12px; text-align: left; font-size: 14px; vertical-align: top; }}
th {{ background: #f0f2f5; white-space: nowrap; }}
th.sortable {{ cursor: pointer; user-select: none; }}
th.asc::after {{ content: ' ↑'; }}
th.desc::after {{ content: ' ↓'; }}

tr.hidden {{ background: #fff7f7; color: #888; }}
tr.warning {{ background: #fff8e1; }}
a {{ color: #0066cc; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
.muted {{ color: #999; }}
.badge-status {{ display: inline-block; padding: 2px 10px; border-radius: 3px; font-size: 12px; font-weight: 600; border: 1px solid transparent; white-space: nowrap; }}
.toolbar {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 16px; }}
button.refresh {{ font-family: inherit; font-size: 14px; padding: 8px 18px; border: 1px solid #0066cc; background: #0066cc; color: #fff; border-radius: 4px; cursor: pointer; }}
button.refresh:hover {{ background: #0052a3; }}
button.refresh:disabled {{ background: #9bb6d4; border-color: #9bb6d4; cursor: not-allowed; }}
.modal {{ position: fixed; inset: 0; background: rgba(0,0,0,.4); display: flex; align-items: center; justify-content: center; }}
.modal[hidden] {{ display: none; }}
.modal-box {{ background: #fff; padding: 24px 28px; border-radius: 8px; width: 320px; box-shadow: 0 4px 16px rgba(0,0,0,.2); }}
.modal-box h2 {{ margin: 0 0 8px; font-size: 18px; }}
.modal-box input {{ width: 100%; box-sizing: border-box; padding: 8px 10px; font-size: 15px; margin-bottom: 12px; border: 1px solid #ccc; border-radius: 4px; }}
.modal-box button {{ font-family: inherit; font-size: 14px; padding: 8px 18px; border: none; background: #0066cc; color: #fff; border-radius: 4px; cursor: pointer; }}
.modal-box button:disabled {{ background: #9bb6d4; cursor: not-allowed; }}
.filterbar {{ display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }}
.filter-select {{ position: relative; }}
.filter-toggle {{ font-family: inherit; font-size: 14px; padding: 6px 14px; border: 1px solid #ccc; background: #fff; border-radius: 4px; cursor: pointer; }}
.filter-toggle:hover {{ border-color: #0066cc; }}
.filter-toggle.active {{ border-color: #0066cc; color: #0066cc; }}
.filter-count {{ color: #0066cc; margin-left: 4px; }}
.filter-drop {{ position: absolute; top: 100%; left: 0; z-index: 30; background: #fff; border: 1px solid #ccc; border-radius: 4px; box-shadow: 0 2px 8px rgba(0,0,0,.15); min-width: 220px; margin-top: 4px; }}
.filter-drop[hidden] {{ display: none; }}
.filter-search {{ width: 100%; box-sizing: border-box; font-family: inherit; font-size: 13px; padding: 6px 8px; border: none; border-bottom: 1px solid #eee; outline: none; }}
.filter-options {{ max-height: 240px; overflow-y: auto; padding: 4px 8px; }}
.filter-options label {{ display: block; padding: 4px 6px; font-size: 13px; cursor: pointer; white-space: nowrap; }}
.filter-options label:hover {{ background: #f0f2f5; }}
.filter-options label.active {{ background: #e8f0fe; }}
.filter-options input {{ margin-right: 6px; }}
</style>
</head>
<body>
<div class="toolbar">
<h1>Отчёт по вакансиям</h1>
<button id="refresh-btn" class="refresh" type="button">Обновить</button>
</div>
<div class="meta">Сформирован: {generated_at} · Найдено: {found} · После фильтров: {after_filters} · В отчёте: {scored} · В работе: {persisted} · Жёлтые: {yellow} · Скрыто: {hidden}</div>

<div class="filterbar">
  <div class="filter-select" data-filter="company">
    <button class="filter-toggle" type="button">Компания <span class="filter-count"></span></button>
    <div class="filter-drop" hidden>
      <input class="filter-search" type="text" placeholder="Поиск…">
      <div class="filter-options"></div>
    </div>
  </div>
  <div class="filter-select" data-filter="source">
    <button class="filter-toggle" type="button">Источник <span class="filter-count"></span></button>
    <div class="filter-drop" hidden>
      <input class="filter-search" type="text" placeholder="Поиск…">
      <div class="filter-options"></div>
    </div>
  </div>
  <div class="filter-select" data-filter="status">
    <button class="filter-toggle" type="button">Статус <span class="filter-count"></span></button>
    <div class="filter-drop" hidden>
      <input class="filter-search" type="text" placeholder="Поиск…">
      <div class="filter-options"></div>
    </div>
  </div>
</div>

<h2>Подходящие вакансии</h2>
{scored_block}

<h2>В работе</h2>
{persisted_block}

<h2>Возможно неактуальные</h2>
{yellow_block}

<h2>Скрытые (мусор / низкий балл / ЗП)</h2>
{hidden_block}

<div id="code-modal" class="modal" hidden>
  <div class="modal-box">
    <h2>Авторизация в Сбер Пульс</h2>
    <p class="muted" id="code-phone"></p>
    <input id="code-input" type="text" inputmode="numeric" autocomplete="one-time-code" placeholder="Код из SMS">
    <button id="code-ok" type="button">Ок</button>
  </div>
</div>

<script>
function attachSort(table) {{
  var headers = table.querySelectorAll('th[data-type]');
  headers.forEach(function (th, index) {{
    th.classList.add('sortable');
    th.addEventListener('click', function () {{
      var type = th.getAttribute('data-type');
      var dir = th.classList.contains('asc') ? -1 : 1;
      headers.forEach(function (h) {{ h.classList.remove('asc', 'desc'); }});
      th.classList.add(dir === 1 ? 'asc' : 'desc');
      var tbody = table.querySelector('tbody');
      var rows = Array.prototype.slice.call(tbody.rows);
      rows.sort(function (a, b) {{
        var av = cellValue(a, index, type);
        var bv = cellValue(b, index, type);
        if (av < bv) {{ return -dir; }}
        if (av > bv) {{ return dir; }}
        return 0;
      }});
      rows.forEach(function (r) {{ tbody.appendChild(r); }});
    }});
  }});
}}
function cellValue(row, index, type) {{
  var cell = row.cells[index];
  var order = cell.getAttribute('data-order');
  if (order !== null && order !== '') {{
    if (type === 'number') {{ return parseFloat(order); }}
    return order;
  }}
  var text = (cell.textContent || '').trim().toLowerCase();
  if (type === 'number') {{
    var n = parseFloat(text.replace(/[^\\d.-]/g, ''));
    return isNaN(n) ? -Infinity : n;
  }}
  return text;
}}
document.querySelectorAll('table.sortable').forEach(attachSort);
</script>
<script>
{filter_script}
</script>
<script>
{status_script}
</script>
<script>
{refresh_script}
</script>
</body>
</html>
"""

_REFRESH_SCRIPT = """
(function () {
  var btn = document.getElementById('refresh-btn');
  var modal = document.getElementById('code-modal');
  var input = document.getElementById('code-input');
  var ok = document.getElementById('code-ok');
  var phoneEl = document.getElementById('code-phone');
  var pollTimer = null;

  if (location.protocol === 'file:') {
    if (btn) { btn.style.display = 'none'; }
    return;
  }

  function setRunning(running) {
    if (running) {
      btn.disabled = true;
      btn.textContent = 'Обновление инфы';
    } else {
      btn.disabled = false;
      btn.textContent = 'Обновить';
    }
  }

  function showModal(show) {
    if (show && modal.hidden) { input.value = ''; }
    modal.hidden = !show;
    if (show) { input.focus(); }
  }

  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function poll() {
    fetch('/api/status')
      .then(function (r) { return r.json(); })
      .then(function (s) {
        if (s.status === 'running') {
          setRunning(true);
          showModal(false);
        } else if (s.status === 'need_code') {
          setRunning(true);
          if (s.phone) { phoneEl.textContent = 'Код отправлен на ' + s.phone; }
          showModal(true);
        } else if (s.status === 'done') {
          stopPolling();
          setRunning(false);
          location.reload();
        } else if (s.status === 'error') {
          stopPolling();
          setRunning(false);
          alert('Ошибка обновления: ' + (s.error || ''));
        } else {
          setRunning(false);
          showModal(false);
        }
      })
      .catch(function () {
        stopPolling();
        setRunning(false);
      });
  }

  btn.addEventListener('click', function () {
    if (btn.disabled) { return; }
    setRunning(true);
    fetch('/api/refresh', { method: 'POST' })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data && data.ok === false) {
          setRunning(false);
          return;
        }
        pollTimer = setInterval(poll, 1500);
        poll();
      })
      .catch(function () {
        setRunning(false);
        alert('Не удалось запустить обновление');
      });
  });

  function submitCode() {
    var code = input.value.trim();
    if (!code || ok.disabled) { return; }
    ok.disabled = true;
    fetch('/api/code', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: code })
    })
      .then(function () {
        showModal(false);
        ok.disabled = false;
        poll();
      })
      .catch(function () {
        ok.disabled = false;
        alert('Не удалось отправить код');
      });
  }

  ok.addEventListener('click', submitCode);
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { submitCode(); }
  });

  fetch('/api/status')
    .then(function (r) { return r.json(); })
    .then(function (s) {
      if (s.status === 'running') {
        setRunning(true);
        pollTimer = setInterval(poll, 1500);
      } else if (s.status === 'need_code') {
        setRunning(true);
        showModal(true);
        pollTimer = setInterval(poll, 1500);
      }
    })
    .catch(function () {});
})();
"""


def _company_html(s: ScoreResult) -> str:
    if s.company_score is None and not s.company_reasons and not s.company_news:
        return ""
    parts: list[str] = []
    if s.company_score is not None:
        head = f"Компания: {s.company_score}/100"
        if s.company_summary:
            head += f" — {s.company_summary}"
        parts.append(head)
    parts.extend(s.company_reasons)
    if s.company_news:
        parts.append(f"Новости: {s.company_news}")
    return "<br>".join(_esc(p) for p in parts)


def _reasons_html(s: ScoreResult) -> str:
    notes = list(s.reasons) + list(s.flags)
    return _esc("; ".join(notes))


def _analysis_html(s: ScoreResult) -> str:
    parts = []
    if s.analysis:
        parts.append(_esc(s.analysis))
    company_text = _company_html(s)
    if company_text:
        parts.append(company_text)
    return "<br>".join(parts)


def _zone_html(s: ScoreResult) -> str:
    parts = list(s.zone_reasons)
    return "<br>".join(_esc(p) for p in parts)


def _score_badge(score: int, kind: str) -> str:
    cls = "bad" if kind == "hidden" else ("warn" if kind == "warning" else "good")
    return f'<span class="badge {cls}">{score}</span>'


_VACANCY_TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — {company}</title>
<style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; margin: 24px; color: #222; background: #f5f6f8; max-width: 960px; }}
a {{ color: #0066cc; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
.nav {{ margin-bottom: 16px; }}
h1 {{ font-size: 24px; margin: 0 0 4px; }}
.company {{ color: #444; font-size: 16px; margin-bottom: 16px; }}
.card {{ background: #fff; border: 1px solid #e2e4e8; border-radius: 6px; padding: 16px 20px; margin-bottom: 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
.card summary {{ font-size: 16px; font-weight: 600; cursor: pointer; user-select: none; }}
.card[open] summary {{ margin-bottom: 12px; }}
table.info {{ border-collapse: collapse; width: 100%; background: #fff; border: 1px solid #e2e4e8; }}
table.info th, table.info td {{ border: 1px solid #e2e4e8; padding: 8px 12px; text-align: left; font-size: 14px; vertical-align: top; }}
table.info th {{ background: #f0f2f5; width: 200px; }}
.badge {{ display: inline-block; padding: 2px 10px; border-radius: 12px; font-weight: 600; }}
.badge.good {{ background: #e3f7e5; color: #1a7f37; }}
.badge.warn {{ background: #fff3cd; color: #8a6d3b; }}
.badge.bad {{ background: #f8d7da; color: #842029; }}
.badge-status {{ display: inline-block; padding: 2px 10px; border-radius: 3px; font-size: 12px; font-weight: 600; border: 1px solid transparent; white-space: nowrap; }}
.status-current {{ display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }}
.status-switch {{ display: flex; align-items: center; gap: 8px; margin-bottom: 16px; flex-wrap: wrap; }}
.status-switch select {{ font-family: inherit; font-size: 14px; padding: 6px 8px; border: 1px solid #ccc; border-radius: 4px; }}
.status-switch button {{ font-family: inherit; font-size: 14px; padding: 6px 14px; border: 1px solid #0066cc; background: #0066cc; color: #fff; border-radius: 4px; cursor: pointer; }}
.status-switch button:hover {{ background: #0052a3; }}
table.history {{ border-collapse: collapse; width: 100%; }}
table.history th, table.history td {{ border: 1px solid #e2e4e8; padding: 6px 10px; text-align: left; font-size: 13px; vertical-align: top; }}
table.history th {{ background: #f0f2f5; }}
table.history td.muted {{ color: #999; }}
.interview-block {{ margin-top: 12px; padding: 12px; border: 1px solid #e2e4e8; border-radius: 6px; background: #fafbfc; }}
.interview-block h3 {{ font-size: 14px; margin: 0 0 8px; }}
.field-row {{ display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }}
.field-row label {{ font-size: 13px; color: #555; min-width: 120px; }}
.field-row input {{ font-family: inherit; font-size: 14px; padding: 6px 8px; border: 1px solid #ccc; border-radius: 4px; flex: 1; min-width: 200px; }}
.field-btn {{ font-family: inherit; font-size: 14px; padding: 6px 14px; border: 1px solid #0066cc; background: #0066cc; color: #fff; border-radius: 4px; cursor: pointer; margin-bottom: 8px; }}
.field-btn:hover {{ background: #0052a3; }}
.field-btn:disabled {{ background: #9bb6d4; border-color: #9bb6d4; cursor: not-allowed; }}
.field-btn.passed {{ background: #1a7f37; border-color: #1a7f37; }}
.field-btn.passed:hover {{ background: #14632b; }}
.notes-form label {{ display: block; margin: 0 0 4px; font-size: 13px; color: #555; }}
.notes-form textarea {{ width: 100%; box-sizing: border-box; font-family: inherit; font-size: 14px; padding: 8px; border: 1px solid #ccc; border-radius: 4px; }}
.quiz-block {{ margin-top: 12px; }}
.quiz-question {{ border: 1px solid #e2e4e8; border-radius: 6px; padding: 12px; margin-bottom: 12px; background: #fafbfc; }}
.quiz-q-title {{ font-weight: 600; margin-bottom: 8px; }}
.quiz-options {{ display: flex; flex-direction: column; gap: 6px; }}
.quiz-opt {{ font-family: inherit; font-size: 14px; text-align: left; padding: 8px 12px; border: 1px solid #ccc; background: #fff; border-radius: 4px; cursor: pointer; }}
.quiz-opt:hover {{ border-color: #0066cc; }}
.quiz-opt.correct {{ border-color: #1a7f37; background: #e3f7e5; color: #1a7f37; font-weight: 600; }}
.quiz-opt.wrong {{ border-color: #d33; background: #fbe3e3; color: #842029; }}
.quiz-explanation {{ margin-top: 10px; padding: 8px 12px; background: #eef3fb; border-radius: 4px; font-size: 13px; line-height: 1.5; }}
.quiz-score {{ margin-top: 12px; font-weight: 700; font-size: 15px; }}
.cover {{ white-space: pre-wrap; line-height: 1.5; }}
.analysis {{ line-height: 1.5; }}
.description {{ white-space: pre-wrap; line-height: 1.5; }}
.muted {{ color: #999; }}
button.copy {{ font-family: inherit; font-size: 14px; padding: 6px 14px; border: 1px solid #0066cc; background: #fff; color: #0066cc; border-radius: 4px; cursor: pointer; margin-bottom: 12px; }}
button.copy:hover {{ background: #0066cc; color: #fff; }}
</style>
</head>
<body>
<div class="nav"><a href="{back_href}">← Назад к отчёту</a></div>
<h1>{title}</h1>
<div class="company">{company}</div>
<table class="info">
<tr><th>Балл</th><td>{score_cell}</td></tr>
<tr><th>ЗП</th><td>{salary}</td></tr>
<tr><th>ЗП (ИИ)</th><td>{estimate}</td></tr>
<tr><th>Формат / локация</th><td>{format}</td></tr>
<tr><th>Источник</th><td>{source}</td></tr>
<tr><th>Дата</th><td>{date}</td></tr>
<tr><th>Ссылка на вакансию</th><td>{link}</td></tr>
</table>
<details class="card">
<summary>Описание вакансии</summary>
<div class="description">{description}</div>
</details>
<details class="card" open>
<summary>Статус кандидата</summary>
{status_block}
{interview_block}
</details>
<details class="card">
<summary>Тест по заметкам</summary>
{quiz_block}
</details>
<details class="card">
<summary>Анализ вакансии</summary>
<div class="analysis">{reasons}</div>
</details>
<details class="card">
<summary>Анализ компании</summary>
<div class="analysis">{analysis}</div>
</details>
<details class="card">
<summary>Итог</summary>
<div class="analysis">{zone_reasons}</div>
</details>
<details class="card">
<summary>Сопроводительное письмо</summary>
{copy_btn}
<div class="cover" id="cover-text">{cover}</div>
</details>
<script>
document.addEventListener('DOMContentLoaded', function () {{
  var btn = document.getElementById('copy-cover');
  var el = document.getElementById('cover-text');
  if (!btn || !el) {{ return; }}
  function done() {{
    var old = btn.textContent;
    btn.textContent = 'Скопировано';
    setTimeout(function () {{ btn.textContent = old; }}, 1500);
  }}
  function fallback(text) {{
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try {{ document.execCommand('copy'); }} catch (e) {{}}
    document.body.removeChild(ta);
  }}
  btn.addEventListener('click', function () {{
    var text = el.textContent;
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(text).then(done, function () {{ fallback(text); done(); }});
    }} else {{
      fallback(text);
      done();
    }}
  }});
}});
</script>
<script>
{status_script}
</script>
<script>
{quiz_script}
</script>
</body>
</html>
"""



_FILTER_SCRIPT = """
(function () {
  var tables = Array.prototype.slice.call(document.querySelectorAll('table.sortable'));
  if (!tables.length) { return; }
  var filters = ['company', 'source', 'status'];

  var colIndex = {};
  tables[0].querySelectorAll('th[data-filter]').forEach(function (th) {
    colIndex[th.getAttribute('data-filter')] = Array.prototype.indexOf.call(th.parentNode.children, th);
  });

  function distinctValues(col) {
    var vals = [];
    var seen = {};
    tables.forEach(function (table) {
      var tbody = table.querySelector('tbody');
      if (!tbody) { return; }
      for (var r = 0; r < tbody.rows.length; r++) {
        var cell = tbody.rows[r].cells[col];
        var text = (cell ? cell.textContent : '').trim();
        if (text && !seen[text]) { seen[text] = true; vals.push(text); }
      }
    });
    return vals.sort();
  }

  var state = {};
  filters.forEach(function (key) {
    if (colIndex[key] !== undefined) { state[key] = { col: colIndex[key], selected: {} }; }
  });

  function applyFilters() {
    tables.forEach(function (table) {
      var tbody = table.querySelector('tbody');
      if (!tbody) { return; }
      for (var r = 0; r < tbody.rows.length; r++) {
        var row = tbody.rows[r];
        var show = true;
        for (var key in state) {
          var s = state[key];
          if (!Object.keys(s.selected).length) { continue; }
          var cell = row.cells[s.col];
          var text = (cell ? cell.textContent : '').trim();
          if (!s.selected[text]) { show = false; break; }
        }
        row.style.display = show ? '' : 'none';
      }
    });
  }

  function closeAll() {
    document.querySelectorAll('.filter-drop').forEach(function (d) { d.hidden = true; });
  }
  document.addEventListener('click', closeAll);

  filters.forEach(function (key) {
    var fs = document.querySelector('.filter-select[data-filter="' + key + '"]');
    if (!fs || !state[key]) { return; }
    var toggle = fs.querySelector('.filter-toggle');
    var drop = fs.querySelector('.filter-drop');
    var search = fs.querySelector('.filter-search');
    var options = fs.querySelector('.filter-options');
    var count = fs.querySelector('.filter-count');
    var s = state[key];

    function updateCount() {
      var n = Object.keys(s.selected).length;
      count.textContent = n ? ('(' + n + ')') : '';
      toggle.classList.toggle('active', n > 0);
    }

    function buildOptions() {
      options.innerHTML = '';
      distinctValues(s.col).forEach(function (v) {
        var label = document.createElement('label');
        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.value = v;
        cb.checked = !!s.selected[v];
        cb.addEventListener('change', function () {
          if (cb.checked) { s.selected[v] = true; } else { delete s.selected[v]; }
          updateCount();
          applyFilters();
        });
        label.appendChild(cb);
        label.appendChild(document.createTextNode(' ' + v));
        options.appendChild(label);
      });
    }

    function applySearch() {
      var q = search.value.trim().toLowerCase();
      var labels = Array.prototype.slice.call(options.children);
      var visible = [];
      labels.forEach(function (label) {
        var cb = label.querySelector('input');
        var show = !q || cb.value.toLowerCase().indexOf(q) !== -1;
        label.style.display = show ? '' : 'none';
        label.classList.remove('active');
        if (show) { visible.push(label); }
      });
      if (q && visible.length === 1) { visible[0].classList.add('active'); }
    }

    function toggleActive() {
      var active = options.querySelector('label.active input');
      if (!active) { return; }
      active.checked = !active.checked;
      if (active.checked) { s.selected[active.value] = true; } else { delete s.selected[active.value]; }
      updateCount();
      applyFilters();
      applySearch();
    }

    toggle.addEventListener('click', function (e) {
      e.stopPropagation();
      if (drop.hidden) {
        closeAll();
        drop.hidden = false;
        search.value = '';
        buildOptions();
        applySearch();
        search.focus();
      } else {
        drop.hidden = true;
      }
    });

    search.addEventListener('input', applySearch);
    search.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); toggleActive(); }
    });
    drop.addEventListener('click', function (e) { e.stopPropagation(); });

    buildOptions();
    updateCount();
  });
})();
"""


_STATUSES_JSON = json.dumps(STATUSES)

_STATUS_REPORT_SCRIPT = """
(function () {
  if (location.protocol === 'file:') { return; }
  var STATUSES = __STATUSES_JSON__;
  var BY_KEY = {};
  STATUSES.forEach(function (s) { BY_KEY[s.key] = s; });
  function badgeFor(key) {
    var m = BY_KEY[key] || BY_KEY['not_sent'];
    return '<span class="badge-status" style="color:' + m.color + ';background:' + m.color + '22;border-color:' + m.color + '44;">' + m.label + '</span>';
  }
  function apply() {
    fetch('/api/statuses').then(function (r) { return r.json(); }).then(function (map) {
      document.querySelectorAll('tr[data-key]').forEach(function (tr) {
        var key = tr.getAttribute('data-key');
        var td = tr.querySelector('.status-cell');
        if (td && map && map[key]) { td.innerHTML = badgeFor(map[key]); }
      });
    }).catch(function () {});
  }
  apply();
  window.addEventListener('pageshow', function (e) { if (e.persisted) { apply(); } });
})();
""".replace("__STATUSES_JSON__", _STATUSES_JSON)

_STATUS_DETAIL_SCRIPT = """
(function () {
  var KEY = __KEY__;
  var STATUSES = __STATUSES_JSON__;
  var BY_KEY = {};
  STATUSES.forEach(function (s) { BY_KEY[s.key] = s; });
  var badge = document.getElementById('status-badge');
  var select = document.getElementById('status-select');
  var apply = document.getElementById('status-apply');
  var historyEl = document.getElementById('status-history');
  var interviewBlock = document.getElementById('interview-block');
  var interviewUrl = document.getElementById('interview-url');
  var interviewDt = document.getElementById('interview-dt');
  var interviewSave = document.getElementById('interview-save');
  var interviewPassed = document.getElementById('interview-passed');
  var passedBtn = document.getElementById('passed-btn');
  var notesForm = document.getElementById('notes-form');
  var notesText = document.getElementById('notes-text');
  var notesSave = document.getElementById('notes-save');
  var fileMode = location.protocol === 'file:';
  var notesOpen = false;

  function meta(key) { return BY_KEY[key] || BY_KEY['not_sent']; }

  function badgeHtml(m) {
    return '<span class="badge-status" style="color:' + m.color + ';background:' + m.color + '22;border-color:' + m.color + '44;">' + m.label + '</span>';
  }

  function fmtDate(s) {
    if (!s) { return ''; }
    var m = /^(\\d{4})-(\\d{2})-(\\d{2})[ T](\\d{2}):(\\d{2})/.exec(s);
    if (m) { return m[3] + '.' + m[2] + '.' + m[1] + ' ' + m[4] + ':' + m[5]; }
    return s;
  }

  function hasPassed(dtStr) {
    if (!dtStr) { return false; }
    var t = new Date(dtStr).getTime();
    return !isNaN(t) && t <= Date.now();
  }

  function renderInterview(info) {
    info = info || {};
    var dt = info.scheduled_at || '';
    var notes = (info.notes || '').trim();
    if (interviewUrl) { interviewUrl.value = info.url || ''; }
    if (interviewDt) { interviewDt.value = dt; }
    if (notesText) { notesText.value = info.notes || ''; }
    if (notes.length) { notesOpen = true; }
    var passed = hasPassed(dt);
    if (notesForm) { notesForm.hidden = !notesOpen; }
    if (interviewPassed) { interviewPassed.hidden = notesOpen || !passed; }
  }

  function loadInterview() {
    if (fileMode || !interviewBlock) { return; }
    interviewBlock.hidden = false;
    fetch('/api/vacancy/interview?key=' + encodeURIComponent(KEY))
      .then(function (r) { return r.json(); })
      .then(renderInterview)
      .catch(function () {});
  }

  function render(data) {
    var status = (data && data.status) ? data.status : 'not_sent';
    if (badge) {
      var m = meta(status);
      badge.textContent = m.label;
      badge.style.color = m.color;
      badge.style.background = m.color + '22';
      badge.style.borderColor = m.color + '44';
    }
    if (select) { select.value = status; }
    if (historyEl) {
      historyEl.innerHTML = '';
      var history = (data && data.history) || [];
      history.forEach(function (e) {
        var tr = document.createElement('tr');
        var td1 = document.createElement('td');
        td1.innerHTML = badgeHtml(meta(e.status));
        var td2 = document.createElement('td');
        td2.textContent = fmtDate(e.created_at);
        tr.appendChild(td1);
        tr.appendChild(td2);
        historyEl.appendChild(tr);
      });
      if (!history.length) {
        var tr = document.createElement('tr');
        var td = document.createElement('td');
        td.colSpan = 2;
        td.className = 'muted';
        td.textContent = 'Переводов ещё не было';
        tr.appendChild(td);
        historyEl.appendChild(tr);
      }
    }
    if (status === 'tech_interview') {
      loadInterview();
    } else if (interviewBlock) {
      interviewBlock.hidden = true;
    }
  }

  function refresh() {
    if (fileMode) { return; }
    fetch('/api/vacancy/status?key=' + encodeURIComponent(KEY))
      .then(function (r) { return r.json(); })
      .then(render)
      .catch(function () {});
  }

  function changeStatus() {
    if (fileMode || !select || !apply) { return; }
    apply.disabled = true;
    fetch('/api/vacancy/status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: KEY, status: select.value })
    })
      .then(function (r) { return r.json(); })
      .then(render)
      .catch(function () { alert('Не удалось изменить статус'); })
      .then(function () { apply.disabled = false; });
  }

  function saveInterview() {
    if (fileMode || !interviewSave) { return; }
    interviewSave.disabled = true;
    fetch('/api/vacancy/interview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: KEY, url: interviewUrl ? interviewUrl.value : '', scheduled_at: interviewDt ? interviewDt.value : '' })
    })
      .then(function (r) { return r.json(); })
      .then(renderInterview)
      .catch(function () { alert('Не удалось сохранить встречу'); })
      .then(function () { interviewSave.disabled = false; });
  }

  function saveNotes() {
    if (fileMode || !notesSave) { return; }
    notesSave.disabled = true;
    fetch('/api/vacancy/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: KEY, notes: notesText ? notesText.value : '' })
    })
      .then(function (r) { return r.json(); })
      .then(renderInterview)
      .catch(function () { alert('Не удалось сохранить заметки'); })
      .then(function () { notesSave.disabled = false; });
  }

  if (apply) { apply.addEventListener('click', changeStatus); }
  if (interviewSave) { interviewSave.addEventListener('click', saveInterview); }
  if (notesSave) { notesSave.addEventListener('click', saveNotes); }
  if (passedBtn) {
    passedBtn.addEventListener('click', function () {
      notesOpen = true;
      if (notesForm) { notesForm.hidden = false; }
      if (interviewPassed) { interviewPassed.hidden = true; }
      if (notesText) { notesText.focus(); }
    });
  }
  if (fileMode && select) { select.disabled = true; }
  if (fileMode && apply) { apply.disabled = true; }
  if (fileMode && interviewBlock) { interviewBlock.hidden = true; }
  refresh();
})();
"""


def _status_block_html(status: str, history: list[dict]) -> str:
    status = status or DEFAULT_STATUS
    options = []
    for s in STATUSES:
        sel = " selected" if s["key"] == status else ""
        options.append(f'<option value="{_esc(s["key"])}"{sel}>{_esc(s["label"])}</option>')
    rows = []
    for h in history or []:
        rows.append(
            f'<tr><td>{_status_badge(h.get("status", DEFAULT_STATUS))}</td>'
            f'<td>{_esc(_fmt_status_date(h.get("created_at", "")))}</td></tr>'
        )
    if not rows:
        rows.append('<tr><td class="muted" colspan="2">Переводов ещё не было</td></tr>')
    color = status_color(status)
    return (
        f'<div class="status-current"><span class="badge-status" id="status-badge" '
        f'style="color:{color};background:{color}22;border-color:{color}44;">{_esc(status_label(status))}</span></div>'
        f'<div class="status-switch">'
        f'<select id="status-select">{"".join(options)}</select>'
        f'<button id="status-apply" type="button">Сменить статус</button>'
        f'</div>'
        f'<h3 style="font-size:14px;margin:12px 0 6px;">История переводов</h3>'
        f'<table class="history"><thead><tr><th>Статус</th><th>Дата</th></tr></thead>'
        f'<tbody id="status-history">{"".join(rows)}</tbody></table>'
    )


_INTERVIEW_BLOCK = """
<div class="interview-block" id="interview-block" hidden>
  <h3>Техническое собеседование</h3>
  <div class="field-row">
    <label for="interview-url">Ссылка на встречу</label>
    <input type="url" id="interview-url" placeholder="https://meet.google.com/...">
  </div>
  <div class="field-row">
    <label for="interview-dt">Дата и время</label>
    <input type="datetime-local" id="interview-dt">
  </div>
  <button id="interview-save" class="field-btn" type="button">Сохранить</button>
  <div class="interview-passed" id="interview-passed" hidden>
    <button id="passed-btn" class="field-btn passed" type="button">Техсобес прошёл</button>
  </div>
  <div class="notes-form" id="notes-form" hidden>
    <label for="notes-text">Заметки</label>
    <textarea id="notes-text" rows="5" placeholder="Вопросы, на которые не ответил, впечатления..."></textarea>
    <button id="notes-save" class="field-btn" type="button" style="margin-top:8px;">Сохранить заметки</button>
  </div>
</div>
"""

_QUIZ_BLOCK = """
<div class="quiz-block">
  <p class="muted" id="quiz-hint">Тест составляется ИИ (DeepSeek) по вашим заметкам с собеседования: по каждому пункту заметок по несколько вопросов с 4 вариантами ответа.</p>
  <button id="quiz-start" class="field-btn" type="button">Начать тест</button>
  <div id="quiz-status" class="muted"></div>
  <div id="quiz-body"></div>
</div>
"""

_QUIZ_SCRIPT = """
(function () {
  var KEY = __KEY__;
  var start = document.getElementById('quiz-start');
  var statusEl = document.getElementById('quiz-status');
  var body = document.getElementById('quiz-body');
  var fileMode = location.protocol === 'file:';

  function renderQuiz(questions) {
    body.innerHTML = '';
    var answered = 0, correctCount = 0;
    questions.forEach(function (q, qi) {
      var div = document.createElement('div');
      div.className = 'quiz-question';
      var title = document.createElement('div');
      title.className = 'quiz-q-title';
      title.textContent = (qi + 1) + '. ' + q.question;
      div.appendChild(title);
      var opts = document.createElement('div');
      opts.className = 'quiz-options';
      q.options.forEach(function (opt, oi) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'quiz-opt';
        b.textContent = opt;
        b.addEventListener('click', function () {
          if (div.getAttribute('data-done')) { return; }
          div.setAttribute('data-done', '1');
          var isCorrect = oi === q.correct;
          if (isCorrect) { b.classList.add('correct'); correctCount++; }
          else {
            b.classList.add('wrong');
            opts.querySelectorAll('.quiz-opt')[q.correct].classList.add('correct');
          }
          var expl = document.createElement('div');
          expl.className = 'quiz-explanation';
          var head = document.createElement('strong');
          if (isCorrect) {
            head.textContent = 'Верно. ';
          } else {
            head.textContent = 'Неверно. Правильный ответ: ' + q.options[q.correct] + '. ';
          }
          expl.appendChild(head);
          expl.appendChild(document.createTextNode(q.explanation || ''));
          div.appendChild(expl);
          answered++;
          if (answered === questions.length) {
            var sum = document.createElement('div');
            sum.className = 'quiz-score';
            sum.textContent = 'Результат: ' + correctCount + ' из ' + questions.length;
            body.appendChild(sum);
          }
        });
        opts.appendChild(b);
      });
      div.appendChild(opts);
      body.appendChild(div);
    });
  }

  start.addEventListener('click', function () {
    if (fileMode || start.disabled) { return; }
    start.disabled = true;
    statusEl.textContent = 'ИИ формирует вопросы… (может занять 20–40 сек)';
    body.innerHTML = '';
    fetch('/api/quiz/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: KEY })
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data && data.error) {
          statusEl.textContent = data.error;
          start.disabled = false;
          return;
        }
        var questions = (data && data.questions) || [];
        if (!questions.length) {
          statusEl.textContent = 'Вопросы не сформированы. Попробуйте ещё раз.';
          start.disabled = false;
          return;
        }
        statusEl.textContent = '';
        renderQuiz(questions);
        start.disabled = false;
      })
      .catch(function () {
        statusEl.textContent = 'Не удалось сформировать тест (сеть/ИИ). Попробуйте ещё раз.';
        start.disabled = false;
      });
  });

  if (fileMode) {
    start.disabled = true;
    statusEl.textContent = 'Тест доступен при запуске через веб-сервер (python main.py --serve).';
  }
})();
"""


def build_vacancy_page(
    v: Vacancy,
    s: ScoreResult,
    back_href: str = "report.html",
    kind: str = "",
    status: str | None = None,
    history: list[dict] | None = None,
) -> str:
    title = _esc(v.title) or "—"
    company = _esc(v.company) or "—"
    url = _esc(v.url)
    link = f'<a href="{url}" target="_blank" rel="noopener">Открыть вакансию</a>' if v.url else "—"
    description = _esc(v.description) if v.description else '<span class="muted">—</span>'
    reasons = _reasons_html(s) or '<span class="muted">—</span>'
    analysis = _analysis_html(s) or '<span class="muted">—</span>'
    zone_reasons = _zone_html(s) or '<span class="muted">—</span>'
    cover = _esc(s.cover_letter) if s.cover_letter else '<span class="muted">—</span>'
    copy_btn = '<button type="button" id="copy-cover" class="copy">Скопировать</button>' if s.cover_letter else ""
    status_script = _STATUS_DETAIL_SCRIPT.replace("__KEY__", json.dumps(v.dedup_key())).replace(
        "__STATUSES_JSON__", _STATUSES_JSON
    )
    quiz_script = _QUIZ_SCRIPT.replace("__KEY__", json.dumps(v.dedup_key()))
    return _VACANCY_TEMPLATE.format(
        title=title,
        company=company,
        score_cell=_score_badge(s.score, kind),
        salary=_esc(_fmt_salary(v)),
        estimate=_esc(_fmt_estimate(s)),
        format=_esc(_fmt_format(v)),
        source=_esc(v.source),
        date=_esc(_fmt_date(v)),
        link=link,
        description=description,
        reasons=reasons,
        analysis=analysis,
        zone_reasons=zone_reasons,
        cover=cover,
        copy_btn=copy_btn,
        status_block=_status_block_html(status or DEFAULT_STATUS, history or []),
        interview_block=_INTERVIEW_BLOCK,
        quiz_block=_QUIZ_BLOCK,
        status_script=status_script,
        quiz_script=quiz_script,
        back_href=_esc(back_href),
    )


def _row(
    v: Vacancy,
    s: ScoreResult,
    detail_href: str,
    hidden: bool = False,
    warning: bool = False,
    status: str | None = None,
) -> str:
    title = _esc(v.title) or "—"
    company = _esc(v.company) or "—"
    link = f'<a href="{_esc(detail_href)}">{title}</a>'
    score_order = str(s.score)
    est = s.estimated_salary
    est_order = str(int(est)) if est else ""
    date_order = v.published_at.strftime("%Y%m%d") if v.published_at else ""
    cls = "hidden" if hidden else ("warning" if warning else "")
    key = _esc(v.dedup_key())
    return (
        f'<tr class="{cls}" data-key="{key}">'
        f'<td data-type="number" data-order="{score_order}"><b>{s.score}</b></td>'
        f'<td data-type="string">{link}</td>'
        f'<td data-type="string">{company}</td>'
        f'<td data-type="string">{_esc(_fmt_salary(v))}</td>'
        f'<td data-type="number" data-order="{est_order}">{_esc(_fmt_estimate(s))}</td>'
        f'<td data-type="string">{_esc(_fmt_format(v))}</td>'
        f'<td data-type="string">{_esc(v.source)}</td>'
        f'<td data-type="date" data-order="{date_order}">{_esc(_fmt_date(v))}</td>'
        f'<td data-type="string" class="status-cell">{_status_badge(status or DEFAULT_STATUS)}</td></tr>'
    )


def _table(rows: list[str]) -> str:
    cols = [
        ("number", "Балл", ""),
        ("string", "Вакансия", ""),
        ("string", "Компания", "company"),
        ("string", "ЗП", ""),
        ("number", "ЗП (ИИ)", ""),
        ("string", "Формат / локация", ""),
        ("string", "Источник", "source"),
        ("date", "Дата", ""),
        ("string", "Статус", "status"),
    ]
    head = "<table class=\"sortable\"><thead>"
    head += "<tr>" + "".join(
        f'<th data-type="{t}"{(" data-filter=\"" + f + "\"") if f else ""}>{n}</th>'
        for t, n, f in cols
    ) + "</tr>"
    head += "</thead><tbody>"
    if rows:
        return head + "".join(rows) + "</tbody></table>"
    return "<p class=\"meta\">Нет вакансий.</p>"


def build_html_report(
    scored: list[tuple[Vacancy, ScoreResult]],
    yellow: list[tuple[Vacancy, ScoreResult]],
    hidden: list[tuple[Vacancy, ScoreResult]],
    stats: dict,
    detail_dir: str = "report_files",
    report_filename: str = "report.html",
    store=None,
    persisted: list[tuple[Vacancy, ScoreResult]] | None = None,
) -> tuple[str, dict[str, str]]:
    persisted = persisted or []
    statuses = store.current_statuses() if store else {}
    detail_pages: dict[str, str] = {}
    detail_href: dict[int, str] = {}

    groups = [(scored, ""), (persisted, ""), (yellow, "warning"), (hidden, "hidden")]
    idx = 0
    for group, kind in groups:
        for v, s in group:
            idx += 1
            href = f"{detail_dir}/vacancy_{idx:03d}.html"
            detail_href[id(v)] = href
            key = v.dedup_key()
            detail_pages[href] = build_vacancy_page(
                v, s, back_href=f"../{report_filename}", kind=kind,
                status=statuses.get(key),
                history=store.status_history(key) if store else [],
            )

    scored_rows = [_row(v, s, detail_href[id(v)], status=statuses.get(v.dedup_key())) for v, s in scored]
    persisted_rows = [_row(v, s, detail_href[id(v)], status=statuses.get(v.dedup_key())) for v, s in persisted]
    yellow_rows = [_row(v, s, detail_href[id(v)], warning=True, status=statuses.get(v.dedup_key())) for v, s in yellow]
    hidden_rows = [_row(v, s, detail_href[id(v)], hidden=True, status=statuses.get(v.dedup_key())) for v, s in hidden]
    scored_block = _table(scored_rows) if scored else "<p class=\"meta\">Нет новых подходящих вакансий.</p>"
    persisted_block = _table(persisted_rows)
    yellow_block = _table(yellow_rows)
    hidden_block = _table(hidden_rows)
    main_html = _HTML_TEMPLATE.format(
        generated_at=datetime.now().strftime("%d.%m.%Y %H:%M"),
        found=stats.get("found", 0),
        after_filters=stats.get("after_filters", 0),
        scored=len(scored),
        yellow=len(yellow),
        hidden=len(hidden),
        persisted=len(persisted),
        scored_block=scored_block,
        persisted_block=persisted_block,
        yellow_block=yellow_block,
        hidden_block=hidden_block,
        refresh_script=_REFRESH_SCRIPT,
        filter_script=_FILTER_SCRIPT,
        status_script=_STATUS_REPORT_SCRIPT,
    )
    return main_html, detail_pages

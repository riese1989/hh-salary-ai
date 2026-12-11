import argparse
import logging
import os
import shutil
import sys
import time
import webbrowser
from collections import Counter
from datetime import datetime, timedelta

from dotenv import load_dotenv

from scanner.config import Config
from scanner.adapters.hh import HHAdapter
from scanner.adapters.hh_browser import HHBrowserAdapter
from scanner.adapters.habr import HabrAdapter
from scanner.adapters.getmatch import GetmatchAdapter
from scanner.adapters.sber_privet import SberPrivetAdapter
from scanner.adapters.x5 import X5Adapter
from scanner.adapters.alfa import AlfaAdapter
from scanner.adapters.vk import VKAdapter
from scanner.adapters.ozon import OzonAdapter
from scanner.adapters.tbank import TbankAdapter
from scanner.adapters.vtb import VtbAdapter
from scanner.adapters.rwb import RwbAdapter
from scanner.adapters.yandex import YandexAdapter
from scanner.adapters.magnit import MagnitAdapter
from scanner.adapters.godigital import GodigitalAdapter
from scanner.adapters.hirehi import HirehiAdapter
from scanner.dedup import dedup_prefer_career
from scanner.filters import apply_filters, has_exclude_keywords, is_too_old, is_foreign_office
from scanner.progress import draw_status
from scanner.report import build_html_report
from scanner.scoring import Scorer
from scanner.statuses import DEFAULT_STATUS, is_active_status
from scanner.store import Store

log = logging.getLogger("scanner")

ROOT = os.path.dirname(os.path.abspath(__file__))

FLAG_RU = {
    "fake_collection": "сбор резюме / кадровый резерв",
    "low_salary": "низкая зарплата",
    "vague": "расплывчатое/пустое описание",
    "duplicate": "дубль вакансии",
    "mismatch": "несоответствие профилю (стек/уровень)",
    "good_match": "хорошее соответствие",
    "no_salary": "зарплата не указана",
    "salary_unknown": "зарплата не указана",
    "too_old": "устаревшая вакансия",
    "remote": "удалённо",
}


def _describe_flags(flags) -> str:
    seen = []
    for f in flags or []:
        txt = FLAG_RU.get(str(f).lower(), str(f))
        if txt not in seen:
            seen.append(txt)
    return ", ".join(seen)


def build_adapters(cfg: Config):
    runtime = cfg.runtime
    adapters = []
    for name in cfg.enabled_sources():
        source_cfg = cfg.sources[name]
        adapter_name = source_cfg.get("adapter", "")
        if adapter_name == "hh_api":
            adapters.append(HHAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "hh_browser":
            adapters.append(HHBrowserAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "habr_api":
            adapters.append(HabrAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "getmatch_api":
            adapters.append(GetmatchAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "sber_privet_oauth":
            adapters.append(SberPrivetAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "x5_api":
            adapters.append(X5Adapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "alfa_api":
            adapters.append(AlfaAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "vk_api":
            adapters.append(VKAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "ozon_api":
            adapters.append(OzonAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "tbank_graphql":
            adapters.append(TbankAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "vtb_api":
            adapters.append(VtbAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "rwb_api":
            adapters.append(RwbAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "yandex_browser":
            adapters.append(YandexAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "magnit_api":
            adapters.append(MagnitAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "godigital":
            adapters.append(GodigitalAdapter(source_cfg, runtime, cfg.search))
        elif adapter_name == "hirehi_html":
            adapters.append(HirehiAdapter(source_cfg, runtime, cfg.search))
        else:
            log.warning("Нет реализации адаптера %s для источника %s", adapter_name, name)
    return adapters


def _open_report(path: str) -> None:
    try:
        os.startfile(path)
    except Exception:
        try:
            webbrowser.open(f"file:///{path}")
        except Exception:
            pass


def run_scan(cfg: Config, args, progress: bool = True) -> dict:
    store = Store(cfg.runtime.get("db_path", "history.db"))

    adapters = build_adapters(cfg)
    adapter_by_name = {a.name: a for a in adapters}
    all_vacancies = []
    fetched_ok = False
    for a in adapters:
        try:
            vs = a.fetch()
            fetched_ok = True
            log.info("Источник %s: %d вакансий", a.name, len(vs))
            all_vacancies.extend(vs)
        except Exception as e:
            log.error("Источник %s: ошибка: %s", a.name, e)

    stats = {"found": len(all_vacancies)}

    filter_reasons = Counter()
    kept = []
    for v in all_vacancies:
        ok, reasons = apply_filters(v, cfg.search)
        if ok:
            kept.append(v)
        else:
            for r in reasons:
                filter_reasons[r] += 1
            log.debug("Отфильтрована %s (%s): %s", v.title, v.source, reasons)

    for v in kept:
        adapter = adapter_by_name.get(v.source)
        if adapter:
            adapter.enrich(v)

    before_foreign = len(kept)
    kept = [v for v in kept if not is_foreign_office(v, cfg.search)]
    foreign_removed = before_foreign - len(kept)
    if foreign_removed:
        filter_reasons["foreign_location"] += foreign_removed
        log.info("Отсеяно по зарубежной локации (офис/гибрид): %d", foreign_removed)

    before_exclude = len(kept)
    kept = [v for v in kept if not has_exclude_keywords(v, cfg.search)]
    excluded_by_keywords = before_exclude - len(kept)

    stats["after_filters"] = len(kept)

    if cfg.dedup_career:
        career_sources = {name for name, sc in cfg.sources.items() if sc.get("career")}
        before_dedup = len(kept)
        kept = dedup_prefer_career(kept, career_sources)
        removed = before_dedup - len(kept)
        if removed:
            log.info("Дедупликация (предпочтение карьерным сайтам) убрала: %d", removed)

    scorer = Scorer(cfg.scoring, cfg.search)
    warning_sources = {name for name, sc in cfg.sources.items() if sc.get("warning")}
    scored = []
    yellow = []
    hidden = []
    hidden_reasons = Counter()
    total = len(kept)
    if total:
        log.info("ИИ-обработка: %d вакансий (скоринг, компания, письмо)...", total)
    for i, v in enumerate(kept, 1):
        if progress and total:
            draw_status("ИИ-обработка", i - 1, total, v.title)
        s = scorer.score(v)
        company = scorer.analyze_company(v)
        if company:
            s.company_score = company.get("score")
            s.company_summary = company.get("summary", "")
            s.company_reasons = company.get("reasons", [])
            s.company_news = company.get("news", "")
        reject_reasons = []
        flag_txt = _describe_flags(s.flags)
        if s.is_suspicious:
            msg = "ИИ пометил вакансию как мусор"
            reject_reasons.append(msg + (f": {flag_txt}" if flag_txt else ""))
            hidden_reasons["мусор"] += 1
        if s.score < scorer.min_score:
            msg = f"Балл {s.score} ниже порога {scorer.min_score}"
            reject_reasons.append(msg + (f": {flag_txt}" if flag_txt else ""))
            hidden_reasons[f"балл < {scorer.min_score}"] += 1
        if reject_reasons:
            s.zone_reasons = reject_reasons
            hidden.append((v, s))
            log.debug("Скрыта (%s): %s @ %s — %s", ", ".join(reject_reasons), v.title, v.company, s.flags)
        else:
            s.cover_letter = scorer.make_cover_letter(v)
            yellow_reasons = []
            if v.source in warning_sources:
                yellow_reasons.append(f"Источник «{v.source}» помечен как warning — данные могут быть неполными")
            if is_too_old(v, cfg.search):
                s.flags.append("too_old")
                yellow_reasons.append(f"Вакансия старше {cfg.search.get('date_posted_days', 7)} дней")
            if yellow_reasons:
                s.zone_reasons = yellow_reasons
                yellow.append((v, s))
            else:
                s.zone_reasons = ["Прошла все жёсткие фильтры, балл выше порога, без признаков мусора"]
                scored.append((v, s))
    if progress and total:
        draw_status("ИИ-обработка", total, total)
        print()
    log.info("ИИ-обработка завершена: в отчёте %d, жёлтых %d, скрыто %d", len(scored), len(yellow), len(hidden))

    scored.sort(key=lambda x: x[1].score, reverse=True)
    yellow.sort(key=lambda x: x[1].score, reverse=True)
    stats["hidden"] = len(hidden)

    llm_failed = scorer.llm_enabled and scorer.llm_failed
    success = fetched_ok

    out_path = getattr(args, "out_html", None) or cfg.runtime.get("html_report", "report.html")
    if not os.path.isabs(out_path):
        out_path = os.path.join(ROOT, out_path)
    abs_path = os.path.abspath(out_path)

    error = ""
    if not success:
        error = "все источники не ответили (сеть?)"
        log.error("Скан не завершён успешно: %s — отчёт не обновлён", error)
        store.close()
        return {
            "success": False,
            "error": error,
            "stats": stats,
            "abs_path": abs_path,
            "scored": scored,
            "yellow": yellow,
            "hidden": hidden,
            "store": None,
            "filter_reasons": filter_reasons,
            "excluded_by_keywords": excluded_by_keywords,
            "hidden_reasons": hidden_reasons,
            "llm_failed": llm_failed,
        }

    if llm_failed:
        log.warning("ИИ был недоступен — отчёт сформирован без ИИ-оценок (эвристика)")

    persisted = []
    if not args.dry_run:
        for v, s in scored + yellow + hidden:
            store.save_vacancy(v, s)
        statuses = store.current_statuses()
        current_keys = {v.dedup_key() for v, s in scored + yellow + hidden}
        for key in store.saved_keys():
            st = statuses.get(key) or DEFAULT_STATUS
            if is_active_status(st) and key not in current_keys:
                saved = store.get_saved_vacancy(key)
                if saved:
                    v2, s2 = saved
                    note = "Сохранена из истории — больше не найдена на источниках"
                    s2.zone_reasons = [note] if not s2.zone_reasons else s2.zone_reasons + [note]
                    persisted.append((v2, s2))
    persisted.sort(key=lambda x: x[1].score, reverse=True)

    report_dir = os.path.dirname(abs_path)
    detail_dir = "report_files"

    html_report, detail_pages = build_html_report(
        scored, yellow, hidden, stats,
        persisted=persisted,
        detail_dir=detail_dir,
        report_filename=os.path.basename(abs_path),
        store=store,
    )
    with open(abs_path, "w", encoding="utf-8") as f:
        f.write(html_report)
    detail_path = os.path.join(report_dir, detail_dir)
    shutil.rmtree(detail_path, ignore_errors=True)
    os.makedirs(detail_path, exist_ok=True)
    for href, page_html in detail_pages.items():
        page_path = os.path.join(report_dir, href)
        with open(page_path, "w", encoding="utf-8") as f:
            f.write(page_html)

    return {
        "success": True,
        "error": "",
        "stats": stats,
        "abs_path": abs_path,
        "scored": scored,
        "yellow": yellow,
        "hidden": hidden,
        "store": store,
        "filter_reasons": filter_reasons,
        "excluded_by_keywords": excluded_by_keywords,
        "hidden_reasons": hidden_reasons,
        "llm_failed": llm_failed,
    }


def run(args):
    cfg = Config(args.config)
    result = run_scan(cfg, args)

    if not result.get("success"):
        print(f"Скан не удался: {result.get('error') or 'неизвестная ошибка'} — отчёт не обновлён.")
        return

    stats = result["stats"]
    scored = result["scored"]
    yellow = result["yellow"]
    store = result["store"]

    print(f"Готово. Найдено: {stats['found']} · После фильтров: {stats['after_filters']} · "
          f"В отчёте: {len(scored)} · Жёлтые: {len(yellow)} · Скрыто: {len(result['hidden'])}")
    if result.get("llm_failed"):
        print("⚠ ИИ был недоступен — отчёт сформирован без ИИ-оценок (эвристика).")
    print(f"HTML-отчёт: {result['abs_path']}")
    _open_report(result["abs_path"])

    if result["filter_reasons"] or result["excluded_by_keywords"]:
        print("\nОтсев по жёстким фильтрам:")
        for r, c in result["filter_reasons"].most_common():
            print(f"  {r}: {c}")
        if result["excluded_by_keywords"]:
            print(f"  exclude_keywords: {result['excluded_by_keywords']}")

    if result["hidden_reasons"]:
        print("\nОтсев по скорингу:")
        for r, c in result["hidden_reasons"].most_common():
            print(f"  {r}: {c}")

    if args.dry_run:
        print("\nDRY-RUN: история не обновлена.")
        store.close()
        return

    for v, s in scored + yellow:
        store.mark_seen(v, s.score)
    print(f"Обновлено в истории: {len(scored) + len(yellow)} вакансий.")
    store.close()


def serve(args):
    from scanner.web import ScanManager, serve_report

    cfg = Config(args.config)
    out_path = getattr(args, "out_html", None) or cfg.runtime.get("html_report", "report.html")
    if not os.path.isabs(out_path):
        out_path = os.path.join(ROOT, out_path)
    abs_path = os.path.abspath(out_path)
    report_dir = os.path.dirname(abs_path)
    report_filename = os.path.basename(abs_path)

    manager = ScanManager(cfg, args, run_scan, Store(cfg.runtime.get("db_path", "history.db")))
    server = serve_report(manager, report_dir, report_filename, args.host, args.port)

    url = f"http://{args.host}:{args.port}/"
    print(f"Сервер отчёта запущен: {url}")
    print(f"Отчёт: {abs_path}")
    print("Нажмите Ctrl+C для остановки.")

    if not os.path.exists(abs_path):
        print("Отчёта ещё нет — запускаю первичное обновление...")
        manager.start_refresh()
    elif args.refresh:
        print("Обновляю отчёт в фоне...")
        manager.start_refresh()
    else:
        print("Сервер запущен без обновления. Нажмите «Обновить» для нового скана.")

    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print("\nОстановлено.")


def next_run_time(now: datetime, interval_hours: int, minute: int) -> datetime:
    t = now.replace(second=0, microsecond=0)
    if t.minute > minute:
        t = (t + timedelta(hours=1)).replace(minute=minute)
    elif t.minute < minute:
        t = t.replace(minute=minute)
    while t.hour % interval_hours != 0:
        t = t.replace(minute=minute) + timedelta(hours=1)
    while t <= now:
        t = t + timedelta(hours=interval_hours)
    return t


def daemon(args):
    cfg = Config(args.config)
    interval = max(1, args.interval_hours)
    minute = min(max(0, args.minute), 59)
    log.info("Демон запущен: обновление каждые %d ч в %02d мин", interval, minute)
    while True:
        now = datetime.now()
        nxt = next_run_time(now, interval, minute)
        wait = (nxt - now).total_seconds()
        log.info("Следующее обновление: %s (через %.0f сек)", nxt.strftime("%Y-%m-%d %H:%M"), wait)
        time.sleep(wait)
        try:
            result = run_scan(cfg, args, progress=False)
            if result.get("success"):
                log.info("Отчёт обновлён: %s", result.get("abs_path"))
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Отчёт обновлён.")
            else:
                log.warning("Обновление пропущено: %s", result.get("error"))
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Отчёт не обновлён: {result.get('error')}")
        except Exception as e:
            log.exception("Ошибка запланированного скана: %s", e)


def main():
    load_dotenv()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Сканер вакансий с ИИ-оценкой")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="Без обновления истории")
    parser.add_argument("--out-html", default="report.html", help="Путь к HTML-отчёту")
    parser.add_argument("--verbose", action="store_true", help="Подробный лог")
    parser.add_argument("--serve", action="store_true", help="Запустить веб-сервер отчёта с кнопкой «Обновить» (по умолчанию)")
    parser.add_argument("--refresh", action="store_true", help="Запустить сканирование сразу при старте сервера")
    parser.add_argument("--daemon", action="store_true", help="Фоновый режим: обновлять отчёт по расписанию")
    parser.add_argument("--interval-hours", type=int, default=2, help="Интервал обновления в часах")
    parser.add_argument("--minute", type=int, default=30, help="Минута запуска (0-59)")
    parser.add_argument("--host", default="127.0.0.1", help="Хост для веб-сервера")
    parser.add_argument("--port", type=int, default=8000, help="Порт для веб-сервера")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.daemon:
        daemon(args)
    elif args.dry_run:
        run(args)
    else:
        serve(args)


if __name__ == "__main__":
    main()

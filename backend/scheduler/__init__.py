from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import Session

from backend.core.database import get_session_local
from backend.models.task import Task
from backend.services.tasks import run_task_once
from backend.utils.memory import trim_memory

logger = logging.getLogger("backend.scheduler")
scheduler: AsyncIOScheduler | None = None
_sync_lock: asyncio.Lock | None = None
_sync_lock_loop: asyncio.AbstractEventLoop | None = None


def _get_sync_lock() -> asyncio.Lock:
    global _sync_lock, _sync_lock_loop
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None
    if _sync_lock is None or (current_loop is not None and _sync_lock_loop is not current_loop):
        _sync_lock = asyncio.Lock()
        _sync_lock_loop = current_loop
    return _sync_lock


def _get_configured_tz() -> ZoneInfo | None:
    try:
        from backend.core.config import get_settings

        tz_name = str(get_settings().timezone or "").strip()
        if tz_name:
            return ZoneInfo(tz_name)
    except Exception:
        pass
    return None


def _now_in_configured_tz() -> datetime:
    tz = _get_configured_tz()
    if tz is not None:
        return datetime.now(tz).replace(tzinfo=None)
    return datetime.now()


def _parse_clock_time(value: str):
    cleaned = str(value or "").strip()
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(cleaned, fmt).time()
        except ValueError:
            continue
    raise ValueError(f"Invalid clock time: {value}")


def _compute_range_delay_seconds(start_str: str, end_str: str, now: datetime) -> float:
    """Compute bounded remaining range delay window in seconds (handles misfire & overnight)."""
    start_time = _parse_clock_time(start_str)
    end_time = _parse_clock_time(end_str)
    start_dt = now.replace(
        hour=start_time.hour,
        minute=start_time.minute,
        second=start_time.second,
        microsecond=0,
    )
    end_dt = now.replace(
        hour=end_time.hour,
        minute=end_time.minute,
        second=end_time.second,
        microsecond=0,
    )
    is_overnight = end_dt < start_dt
    if is_overnight:
        end_dt += timedelta(days=1)

    if now >= start_dt:
        if now >= end_dt:
            return 0.0
        return max(0.0, (end_dt - now).total_seconds())
    return max(0.0, (end_dt - start_dt).total_seconds())


def _triggers_equivalent(existing_trigger: object, new_trigger: object) -> bool:
    """Return True when two APScheduler triggers represent the exact same schedule."""
    if type(existing_trigger) is not type(new_trigger):
        return False
    if isinstance(existing_trigger, IntervalTrigger) and isinstance(new_trigger, IntervalTrigger):
        return (
            existing_trigger.interval == new_trigger.interval
            and str(existing_trigger.timezone) == str(new_trigger.timezone)
        )
    if isinstance(existing_trigger, CronTrigger) and isinstance(new_trigger, CronTrigger):
        return (
            str(existing_trigger.timezone) == str(new_trigger.timezone)
            and tuple((f.name, str(f)) for f in existing_trigger.fields)
            == tuple((f.name, str(f)) for f in new_trigger.fields)
        )
    return str(existing_trigger) == str(new_trigger)


def create_cron_trigger(cron_str: str, timezone: ZoneInfo | str | None = None) -> CronTrigger:
    """自动解析格式并创建 CronTrigger，支持 5位和6位 cron 表达式以及 HH:MM 或 HH:MM:SS"""
    if not isinstance(cron_str, str) or not cron_str.strip():
        raise ValueError("Cron expression cannot be empty")
    raw = cron_str.strip()
    tz = timezone if timezone is not None else _get_configured_tz()

    if ":" in raw and " " not in raw:
        parts = raw.split(":")
        if len(parts) == 2:
            hour, minute = parts
            raw = f"0 {int(minute)} {int(hour)} * * *"
        elif len(parts) == 3:
            hour, minute, second = parts
            raw = f"{int(second)} {int(minute)} {int(hour)} * * *"
        else:
            raise ValueError(f"Invalid clock time: {cron_str}")

    parts = raw.split()
    if len(parts) == 6:
        return CronTrigger(
            second=parts[0],
            minute=parts[1],
            hour=parts[2],
            day=parts[3],
            month=parts[4],
            day_of_week=parts[5],
            timezone=tz,
        )
    return CronTrigger.from_crontab(raw, timezone=tz)


async def _job_run_task(task_id: int) -> None:
    db: Session = get_session_local()()
    try:
        # 这里的查询是同步的，对于 SQLite 且任务量不大可以接受
        task = db.query(Task).filter(Task.id == task_id).first()
        if not task or not task.enabled:
            return
        # run_task_once 将被改为 async
        await run_task_once(db, task)
    except asyncio.CancelledError:
        logger.info("Scheduler: DB task %s cancelled", task_id)
    except Exception as exc:
        logger.error("Scheduler: DB task %s failed: %s", task_id, exc, exc_info=True)
    finally:
        db.close()
        trim_memory()


async def _job_run_sign_task(account_name: str, task_name: str) -> None:
    """运行签到任务的 Job 包装器"""
    import asyncio
    import logging
    import random

    from backend.services.sign_tasks import get_sign_task_service

    logger = logging.getLogger("backend.scheduler")
    try:
        logger.info(f"Scheduler: 正在运行签到任务 {task_name} (账号: {account_name})")

        # 获取任务配置，检查是否为随机时间段模式
        sign_task_service = get_sign_task_service()
        task_config = sign_task_service.get_task(task_name, account_name)
        if task_config and task_config.get("execution_mode") == "range":
            range_start_str = task_config.get("range_start")
            range_end_str = task_config.get("range_end")

            if range_start_str and range_end_str:
                try:
                    now = _now_in_configured_tz()
                    total_seconds = _compute_range_delay_seconds(
                        range_start_str, range_end_str, now
                    )

                    if total_seconds > 0:
                        # 生成随机延迟
                        delay_seconds = random.uniform(0, total_seconds)
                        logger.info(
                            f"Scheduler: 任务 {task_name} 设置为随机时间段模式 ({range_start_str} - {range_end_str})"
                        )
                        logger.info(
                            f"Scheduler: 将随机等待 {int(delay_seconds)} 秒 ({delay_seconds / 60:.2f} 分钟) 后执行"
                        )

                        await asyncio.sleep(delay_seconds)
                        # Re-verify task still exists and is enabled after long random sleep
                        fresh_cfg = sign_task_service.get_task(task_name, account_name)
                        if not fresh_cfg or fresh_cfg.get("enabled") is False:
                            logger.info(f"Scheduler: 任务 {task_name} 在随机等待期间已被暂停或删除，取消执行")
                            return

                except asyncio.CancelledError:
                    logger.info(f"Scheduler: 任务 {task_name} 随机等待被取消")
                    return
                except Exception as e:
                    logger.error(f"Scheduler: 计算随机时间段延迟失败: {e}，将立即执行")

        # run_task_with_logs 是 async 的，我们使用它
        sign_task_service = get_sign_task_service()
        result = await sign_task_service.run_task_with_logs(account_name, task_name)
        if result.get("success"):
            logger.info(f"Scheduler: 任务 {task_name} 执行成功")
        else:
            logger.error(f"Scheduler: 任务 {task_name} 执行失败: {result.get('error')}")
    except asyncio.CancelledError:
        logger.info(f"Scheduler: 签到任务 {task_name} 已取消")
    except Exception as e:
        logger.error(f"Scheduler: 运行签到任务 {task_name} 失败: {e}", exc_info=True)
    finally:
        trim_memory()


async def _job_run_workflow_snipe(workflow_id: str, hour: int, minute: int, second: int) -> None:
    """Precision snipe wrapper: launches 5s early with target epoch timestamp for pre-warmed firing."""
    from backend.services.workflows import get_workflow_service

    try:
        wf_service = get_workflow_service()
        wf = wf_service.get_workflow(workflow_id)
        if not wf or not wf.get("enabled", True):
            return
        tz = _get_configured_tz()
        now_dt = datetime.now(tz) if tz is not None else datetime.now()
        target_dt = now_dt.replace(hour=hour, minute=minute, second=second, microsecond=0)
        if (target_dt - now_dt).total_seconds() < -10:
            target_dt += timedelta(days=1)
        await wf_service.start_workflow_run(
            workflow_id,
            extra_vars={"_snipe_target_ts": str(target_dt.timestamp())},
        )
    except Exception as exc:
        logger.warning("Snipe workflow %s failed to start: %s", workflow_id, exc)


async def _job_run_workflow(workflow_id: str) -> None:
    """运行定时工作流任务的 Job 包装器"""
    import random

    from backend.services.workflows import get_workflow_service

    try:
        wf_service = get_workflow_service()
        wf = wf_service.get_workflow(workflow_id)
        if not wf or not wf.get("enabled", True):
            return
        if wf_service.is_workflow_running(workflow_id):
            logger.info("Scheduler: 工作流 %s 上一次运行尚未结束，跳过本次重复触发", wf.get("name"))
            return

        if wf.get("trigger_mode") == "interval":
            from backend.services.workflow_modules.triggers import (
                is_hhmm_in_quiet_hours,
                normalize_schedule_days_list,
            )

            allowed_days = set(normalize_schedule_days_list(wf.get("schedule_days")))
            now_dt = _now_in_configured_tz()
            if allowed_days and now_dt.weekday() not in allowed_days:
                logger.info("Scheduler: 间隔工作流 %s 今日不在执行周期内，跳过", wf.get("name"))
                return
            if is_hhmm_in_quiet_hours(wf.get("quiet_hours"), now_dt):
                logger.info("Scheduler: 间隔工作流 %s 处于免打扰时段 (%s)，跳过", wf.get("name"), wf.get("quiet_hours"))
                return

        if wf.get("trigger_mode") == "range":
            start_str = wf.get("range_start")
            end_str = wf.get("range_end")
            if start_str and end_str:
                try:
                    now = _now_in_configured_tz()
                    total_sec = _compute_range_delay_seconds(start_str, end_str, now)
                    if total_sec > 0:
                        delay = random.uniform(0, total_sec)
                        logger.info(
                            "Scheduler: 工作流 %s 随机时间段模式 (%s-%s)，将在 %d 秒后执行",
                            wf.get("name"),
                            start_str,
                            end_str,
                            int(delay),
                        )
                        await asyncio.sleep(delay)
                        # Re-verify workflow still exists and is enabled after random window sleep
                        wf = wf_service.get_workflow(workflow_id)
                        if not wf or not wf.get("enabled", True):
                            logger.info("Scheduler: 工作流 %s 在随机等待期间已被暂停或删除，跳过执行", workflow_id)
                            return
                except asyncio.CancelledError:
                    logger.info("Scheduler: 工作流 %s 随机等待被取消", wf.get("name"))
                    return
                except Exception as exc:
                    logger.warning("Scheduler: 计算工作流随机延迟失败: %s", exc)

        logger.info("Scheduler: 正在运行定时工作流 %s (%s)", wf.get("name"), workflow_id)
        await wf_service.start_workflow_run(workflow_id)
    except asyncio.CancelledError:
        logger.info("Scheduler: 定时工作流 %s 已取消", workflow_id)
    except Exception as exc:
        logger.error("Scheduler: 运行工作流 %s 失败: %s", workflow_id, exc, exc_info=True)
    finally:
        trim_memory()


async def _job_daily_digest() -> None:
    """每日定时汇总日报推送"""
    import logging

    logger = logging.getLogger("backend.scheduler")
    try:
        from backend.services.config import get_config_service
        from backend.services.push_notifications import send_daily_digest

        settings = get_config_service().get_global_settings()
        if not settings.get("daily_digest_enabled"):
            return
        await send_daily_digest(settings, force=False)
    except Exception as exc:
        logger.warning("Scheduler: 每日汇总日报推送失败: %s", exc)
    finally:
        trim_memory()


async def _job_account_health_check() -> None:
    """每日账号 Session 轻巡检与失效告警"""
    import logging

    logger = logging.getLogger("backend.scheduler")
    try:
        from backend.services.config import get_config_service
        from backend.services.push_notifications import run_account_health_check_and_alert

        settings = get_config_service().get_global_settings()
        if not settings.get("account_health_check_enabled"):
            return
        await run_account_health_check_and_alert(settings)
    except Exception as exc:
        logger.warning("Scheduler: 账号定时巡检失败: %s", exc)
    finally:
        trim_memory()


async def _job_daily_catchup() -> None:
    """每日漏签自动补跑扫尾任务"""
    try:
        from backend.services.config import get_config_service
        from backend.services.workflow_modules.catchup import run_daily_catchup_sweep

        settings = get_config_service().get_global_settings()
        if not settings.get("daily_catchup_enabled"):
            return
        res = await run_daily_catchup_sweep()
        if res.get("triggered"):
            logger.info("Scheduler: 漏签自动补跑已触发 %d 个工作流", res["triggered"])
    except Exception as exc:
        logger.warning("Scheduler: 漏签自动补跑任务失败: %s", exc)
    finally:
        trim_memory()


async def _job_account_warmup() -> None:
    """定时账号轻互动保活任务"""
    try:
        from backend.services.config import get_config_service
        from backend.services.warmup import run_account_warmup_sweep

        settings = get_config_service().get_global_settings()
        if not settings.get("warmup_enabled"):
            return
        res = await run_account_warmup_sweep()
        if res.get("warmed"):
            logger.info(
                "Scheduler: 账号轻保活完成 warmed=%d skipped=%d failed=%d",
                res.get("warmed", 0),
                res.get("skipped", 0),
                res.get("failed", 0),
            )
    except Exception as exc:
        logger.warning("Scheduler: 账号轻保活任务失败: %s", exc)


async def _job_proxy_pool_check() -> None:
    """定时静默测活代理池，并在启用故障切换时自动重分配失效账号"""
    try:
        from backend.core.database import get_session_local
        from backend.services.config import get_config_service
        from backend.services.proxy_pool import check_all_proxies, reassign_degraded_proxies

        settings = get_config_service().get_global_settings()
        if not settings.get("proxy_health_check_enabled"):
            return
        res = await check_all_proxies()
        logger.info(
            "Scheduler: 代理池定时测活完成 checked=%d healthy=%d dead=%d",
            res.get("checked", 0),
            res.get("healthy", 0),
            res.get("dead", 0),
        )
        if settings.get("proxy_auto_failover", True) and res.get("dead", 0) > 0:
            db = get_session_local()()
            try:
                rr = reassign_degraded_proxies(db)
                if rr.get("reassigned_count", 0) > 0:
                    logger.info(
                        "Scheduler: 代理故障自动重分配 %d 个账号",
                        rr.get("reassigned_count", 0),
                    )
            except ValueError as exc:
                logger.warning("Scheduler: 代理自动重分配跳过: %s", exc)
            finally:
                db.close()
    except Exception as exc:
        logger.warning("Scheduler: 代理池定时测活失败: %s", exc)
    finally:
        trim_memory()


async def _job_check_loot_expiry() -> None:
    """每小时检查即将过期的战利品/卡密并推送提醒"""
    try:
        from backend.services.loot_vault import check_and_notify_expiring_loot

        notified = await check_and_notify_expiring_loot(within_hours=24)
        if notified:
            logger.info("Scheduler: 已发送 %d 项战利品即将过期提醒", notified)
    except Exception as exc:
        logger.warning("Scheduler: 战利品过期提醒检查失败: %s", exc)
    finally:
        trim_memory()


async def _job_maintenance() -> None:
    """每日维护任务：清理旧任务日志、过期登录审计日志、工作流历史，并整理 SQLite WAL/索引统计"""
    from sqlalchemy import text

    from backend.core.database import get_engine
    from backend.models.login_log import LoginLog
    from backend.utils.time import utc_now

    db: Session = get_session_local()()
    try:
        from backend.services.config import get_config_service
        from backend.services.sign_tasks import get_sign_task_service
        from backend.services.tasks import cleanup_old_logs

        retention_days = max(
            1,
            int(get_config_service().get_global_settings().get("log_retention_days") or 7),
        )

        # 清理数据库任务日志（遵循系统设置的保留天数）
        try:
            count = cleanup_old_logs(db, days=retention_days)
            logger.info("Maintenance: 已清理 %d 条数据库任务日志 (保留 %d 天)", count, retention_days)
        except Exception as exc:
            db.rollback()
            logger.warning("Maintenance: 清理数据库任务日志失败: %s", exc)

        # 清理过期登录审计日志（至少保留 30 天，上限 90 天，防止 LoginLog 表无限增长）
        login_retention_days = min(max(retention_days, 30), 90)
        try:
            cutoff = utc_now() - timedelta(days=login_retention_days)
            removed_logins = (
                db.query(LoginLog)
                .filter(LoginLog.created_at < cutoff)
                .delete(synchronize_session=False)
            )
            db.commit()
            if removed_logins:
                logger.info(
                    "Maintenance: 已清理 %d 条过期登录审计日志 (保留 %d 天)",
                    removed_logins,
                    login_retention_days,
                )
        except Exception as exc:
            db.rollback()
            logger.warning("Maintenance: 清理过期登录审计日志失败: %s", exc)

        # 清理签到任务日志与过期内存状态
        try:
            sign_service = get_sign_task_service()
            sign_service._cleanup_old_logs(retention_days)
            sign_service._prune_stale_entries()
        except Exception as exc:
            logger.warning("Maintenance: 清理签到任务日志失败: %s", exc)

        # 清理工作流历史日志
        try:
            from backend.services.workflows import get_workflow_service

            wf_removed = get_workflow_service().cleanup_old_runs(retention_days)
            if wf_removed:
                logger.info("Maintenance: 已清理 %d 条过期工作流历史记录", wf_removed)
        except Exception as exc:
            logger.warning("Maintenance: 清理工作流历史记录失败: %s", exc)

        # 清理废弃的待验证登录会话
        try:
            from backend.services.telegram import get_telegram_service

            await get_telegram_service().reap_expired_login_sessions()
        except Exception as exc:
            logger.warning("Maintenance: 清理过期登录会话失败: %s", exc)

        # 清理新功能 SQLite 表的过期记录（统一使用 naive UTC 匹配 SQLite DateTime 列）
        try:
            from sqlalchemy import and_, or_

            from backend.models.alpha_drop import AlphaDrop
            from backend.models.ephemeral_join import EphemeralJoin
            from backend.models.loot_item import LootItem

            now_naive = utc_now().replace(tzinfo=None)
            cutoff_30d = now_naive - timedelta(days=30)
            cutoff_90d = now_naive - timedelta(days=90)
            removed_alpha = (
                db.query(AlphaDrop)
                .filter(
                    or_(
                        and_(AlphaDrop.status == "dismissed", AlphaDrop.created_at < cutoff_30d),
                        AlphaDrop.created_at < cutoff_90d,
                    )
                )
                .delete(synchronize_session=False)
            )
            removed_joins = (
                db.query(EphemeralJoin)
                .filter(
                    EphemeralJoin.status == "left",
                    or_(
                        EphemeralJoin.left_at < cutoff_30d,
                        and_(EphemeralJoin.left_at.is_(None), EphemeralJoin.created_at < cutoff_30d),
                    ),
                )
                .delete(synchronize_session=False)
            )
            removed_loot = (
                db.query(LootItem)
                .filter(
                    LootItem.status.in_(("used", "expired")),
                    LootItem.updated_at < cutoff_90d,
                )
                .delete(synchronize_session=False)
            )
            db.commit()
            if removed_alpha or removed_joins or removed_loot:
                logger.info(
                    "Maintenance: 已清理过期自动化记录 alpha=%d, joins=%d, loot=%d",
                    removed_alpha,
                    removed_joins,
                    removed_loot,
                )
        except Exception as exc:
            db.rollback()
            logger.warning("Maintenance: 清理过期自动化记录失败: %s", exc)

        # SQLite WAL 截断、查询规划器统计优化及每日轮转热备（放到后台线程避免阻塞事件循环）
        def _sqlite_maintenance_and_backup():
            try:
                with get_engine().connect() as conn:
                    conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
                    conn.execute(text("PRAGMA optimize"))
            except Exception as exc:
                logger.warning("Maintenance: SQLite 维护优化失败: %s", exc)
            try:
                from backend.core.database import backup_sqlite_database

                backup_file = backup_sqlite_database(max_backups=7)
                if backup_file:
                    logger.info("Maintenance: 已创建 SQLite 热备快照 %s", backup_file.name)
            except Exception as exc:
                logger.warning("Maintenance: SQLite 轮转热备失败: %s", exc)

        await asyncio.to_thread(_sqlite_maintenance_and_backup)
    except Exception as exc:
        logger.error("Maintenance job failed unexpectedly: %s", exc, exc_info=True)
    finally:
        db.close()
        trim_memory()


async def _job_reap_login_sessions() -> None:
    """Periodic lightweight reaper for abandoned SMS / QR Telegram login sessions."""
    try:
        from backend.services.telegram import get_telegram_service

        await get_telegram_service().reap_expired_login_sessions()
    except Exception as exc:
        logger.debug("Reaping expired login sessions failed: %s", exc)


async def sync_jobs() -> None:
    """
    Sync APScheduler jobs from DB tasks table, file-based sign tasks, and workflows.
    Serialized via an asyncio.Lock to avoid concurrent add/remove races.
    """
    if scheduler is None:
        return

    async with _get_sync_lock():
        if scheduler is None:
            return
        _sync_jobs_locked()


def _upsert_scheduled_job(
    existing_jobs: dict[str, object],
    *,
    job_id: str,
    func,
    trigger,
    args: list | None = None,
) -> None:
    """Idempotently add or reschedule a job without resetting unchanged triggers."""
    assert scheduler is not None
    existing = existing_jobs.get(job_id)
    if existing is not None:
        existing_trigger = getattr(existing, "trigger", None)
        existing_args = list(getattr(existing, "args", ()) or ())
        desired_args = list(args or ())
        if (
            existing_trigger is not None
            and _triggers_equivalent(existing_trigger, trigger)
            and existing_args == desired_args
        ):
            return
        try:
            if existing_args == desired_args:
                scheduler.reschedule_job(job_id, trigger=trigger)
                return
        except JobLookupError:
            pass

    add_kwargs = {
        "trigger": trigger,
        "id": job_id,
        "replace_existing": True,
    }
    if args is not None:
        add_kwargs["args"] = args
    scheduler.add_job(func, **add_kwargs)


def _remove_job_safely(job_id: str) -> None:
    if scheduler is None:
        return
    try:
        scheduler.remove_job(job_id)
    except JobLookupError:
        pass
    except Exception as exc:
        logger.warning("Scheduler: 移除任务 %s 失败: %s", job_id, exc)


def _sync_jobs_locked() -> None:
    if scheduler is None:
        return
    tz = _get_configured_tz()
    managed_prefixes = ("db-", "sign-", "wf-", "sys-")
    existing_jobs = {
        job.id: job
        for job in scheduler.get_jobs()
        if job.id.startswith(managed_prefixes)
    }
    existing_ids = set(existing_jobs.keys())
    desired_ids: set[str] = set()
    failed_prefixes: set[str] = set()

    # 1. 同步数据库任务
    db: Session = get_session_local()()
    try:
        tasks = db.query(Task).filter(Task.enabled).all()
        for task in tasks:
            job_id = f"db-{task.id}"
            desired_ids.add(job_id)
            try:
                trigger = create_cron_trigger(task.cron, timezone=tz)
                _upsert_scheduled_job(
                    existing_jobs,
                    job_id=job_id,
                    func=_job_run_task,
                    trigger=trigger,
                    args=[task.id],
                )
            except Exception as e:
                logger.warning("Error scheduling DB task %s: %s", task.id, e)
    except Exception as exc:
        failed_prefixes.add("db-")
        logger.warning("Error syncing DB task jobs: %s", exc)
    finally:
        db.close()

    # 2. 同步签到任务 (SignTask)
    try:
        from backend.services.sign_tasks import get_sign_task_service

        sign_task_service = get_sign_task_service()
        sign_task_service._expand_wildcard_tasks()
        sign_tasks = sign_task_service.list_tasks(force_refresh=True)
        for st in sign_tasks:
            account_name = str(st.get("account_name") or "").strip()
            task_name = str(st.get("name") or "").strip()
            if not account_name or not task_name:
                logger.warning("Skip scheduling sign task with missing account/name: %s", st)
                continue

            job_id = f"sign-{account_name}-{task_name}"

            if not st.get("enabled", True) or st.get("execution_mode") == "listen":
                if job_id in existing_ids:
                    _remove_job_safely(job_id)
                continue

            desired_ids.add(job_id)
            try:
                cron_expr = (
                    st["range_start"]
                    if st.get("execution_mode") == "range" and st.get("range_start")
                    else st["sign_at"]
                )
                trigger = create_cron_trigger(cron_expr, timezone=tz)
                _upsert_scheduled_job(
                    existing_jobs,
                    job_id=job_id,
                    func=_job_run_sign_task,
                    trigger=trigger,
                    args=[account_name, task_name],
                )
            except Exception as e:
                logger.warning("Error scheduling sign task %s: %s", task_name, e)
    except Exception as exc:
        failed_prefixes.add("sign-")
        logger.warning("Error syncing sign task jobs: %s", exc)

    # 3. 同步定时工作流任务 (Workflow)
    try:
        from backend.services.workflows import (
            get_workflow_service,
            schedule_days_to_cron_dow,
        )
        from backend.services.workflow_modules.triggers import (
            normalize_daily_times,
            normalize_interval_minutes,
        )

        wf_svc = get_workflow_service()
        wf_list = wf_svc.list_workflows_raw() if hasattr(wf_svc, "list_workflows_raw") else wf_svc.list_workflows()
        active_workflow_ids: set[str] = set()
        for wf in wf_list:
            wf_id = str(wf.get("id") or "").strip()
            if wf_id and wf.get("enabled", True):
                active_workflow_ids.add(wf_id)
            mode = str(wf.get("trigger_mode") or "manual").strip()
            if not wf_id or mode not in ("daily", "range", "interval") or not wf.get("enabled", True):
                continue
            try:
                if mode == "interval":
                    job_id = f"wf-{wf_id}"
                    desired_ids.add(job_id)
                    mins = normalize_interval_minutes(wf.get("interval_minutes"), 60)
                    trigger = IntervalTrigger(minutes=mins, timezone=tz)
                    _upsert_scheduled_job(
                        existing_jobs,
                        job_id=job_id,
                        func=_job_run_workflow,
                        trigger=trigger,
                        args=[wf_id],
                    )
                    continue

                dow = schedule_days_to_cron_dow(wf.get("schedule_days"))
                if mode == "daily":
                    clocks = normalize_daily_times(
                        wf.get("daily_times"),
                        str(wf.get("schedule_time") or "08:00"),
                        strict=False,
                    )
                else:
                    clocks = [str(wf.get("range_start") or "08:00")]

                for slot_idx, clock_str in enumerate(clocks):
                    job_id = f"wf-{wf_id}" if slot_idx == 0 else f"wf-{wf_id}-{slot_idx}"
                    desired_ids.add(job_id)
                    snipe_enabled = bool(wf.get("snipe_enabled", False)) and mode == "daily"
                    eff_clock = str(wf.get("snipe_time") or "").strip() if (snipe_enabled and slot_idx == 0 and wf.get("snipe_time")) else clock_str
                    job_func = _job_run_workflow
                    job_args = [wf_id]
                    if snipe_enabled and ":" in eff_clock:
                        try:
                            parts_s = eff_clock.strip().split(":")
                            sh = int(parts_s[0])
                            sm = int(parts_s[1])
                            ss = int(parts_s[2]) if len(parts_s) >= 3 else 0
                            base_dt = datetime(2026, 1, 1, sh, sm, ss) - timedelta(seconds=5)
                            eff_clock = base_dt.strftime("%H:%M:%S")
                            job_func = _job_run_workflow_snipe
                            job_args = [wf_id, sh, sm, ss]
                        except (TypeError, ValueError):
                            pass
                    if dow != "*" and ":" in eff_clock and " " not in eff_clock.strip():
                        parts = eff_clock.strip().split(":")
                        h_val = int(parts[0])
                        m_val = int(parts[1])
                        s_val = int(parts[2]) if len(parts) >= 3 else 0
                        trigger = CronTrigger(
                            second=s_val,
                            minute=m_val,
                            hour=h_val,
                            day_of_week=dow,
                            timezone=tz,
                        )
                    else:
                        trigger = create_cron_trigger(eff_clock, timezone=tz)
                    _upsert_scheduled_job(
                        existing_jobs,
                        job_id=job_id,
                        func=job_func,
                        trigger=trigger,
                        args=job_args,
                    )
            except Exception as exc:
                logger.warning("Error scheduling workflow %s: %s", wf_id, exc)

        # Preserve dynamic one-shot cooldown jobs (wf-cd-<wf_id>-<account>) for enabled workflows;
        # prune stale ones whose owning workflow was deleted or disabled.
        valid_cd_prefixes = tuple(f"wf-cd-{wid}-" for wid in active_workflow_ids)
        for job_id in list(existing_ids):
            if not job_id.startswith("wf-cd-"):
                continue
            if valid_cd_prefixes and job_id.startswith(valid_cd_prefixes):
                desired_ids.add(job_id)
            else:
                try:
                    from backend.services.workflow_modules.cooldown import remove_cooldown_entry_and_job

                    remove_cooldown_entry_and_job(job_id)
                except Exception:
                    _remove_job_safely(job_id)
    except Exception as exc:
        failed_prefixes.add("wf-")
        logger.warning("Error syncing workflow jobs: %s", exc)

    # 4. 同步系统级可选定时任务（每日汇总日报 & 账号轻巡检）
    try:
        from backend.services.config import get_config_service

        global_cfg = get_config_service().get_global_settings()
    except Exception as exc:
        failed_prefixes.add("sys-")
        logger.warning("Error reading global settings for system jobs: %s", exc)
        global_cfg = None

    if isinstance(global_cfg, dict):
        if global_cfg.get("daily_digest_enabled"):
            job_id = "sys-daily-digest"
            desired_ids.add(job_id)
            try:
                digest_time = str(global_cfg.get("daily_digest_time") or "22:00").strip() or "22:00"
                trigger = create_cron_trigger(digest_time, timezone=tz)
                _upsert_scheduled_job(
                    existing_jobs,
                    job_id=job_id,
                    func=_job_daily_digest,
                    trigger=trigger,
                )
            except Exception as exc:
                logger.warning("Error scheduling daily digest job: %s", exc)

        if global_cfg.get("account_health_check_enabled"):
            job_id = "sys-account-health"
            desired_ids.add(job_id)
            try:
                check_time = str(global_cfg.get("account_health_check_time") or "07:30").strip() or "07:30"
                trigger = create_cron_trigger(check_time, timezone=tz)
                _upsert_scheduled_job(
                    existing_jobs,
                    job_id=job_id,
                    func=_job_account_health_check,
                    trigger=trigger,
                )
            except Exception as exc:
                logger.warning("Error scheduling account health check job: %s", exc)

        if global_cfg.get("daily_catchup_enabled"):
            job_id = "sys-daily-catchup"
            desired_ids.add(job_id)
            try:
                catchup_time = str(global_cfg.get("daily_catchup_time") or "21:30").strip() or "21:30"
                trigger = create_cron_trigger(catchup_time, timezone=tz)
                _upsert_scheduled_job(
                    existing_jobs,
                    job_id=job_id,
                    func=_job_daily_catchup,
                    trigger=trigger,
                )
            except Exception as exc:
                logger.warning("Error scheduling daily catch-up job: %s", exc)

        if global_cfg.get("warmup_enabled"):
            job_id = "sys-account-warmup"
            desired_ids.add(job_id)
            try:
                hours = max(6, min(168, int(global_cfg.get("warmup_interval_hours") or 24)))
                trigger = IntervalTrigger(hours=hours, timezone=tz)
                _upsert_scheduled_job(
                    existing_jobs,
                    job_id=job_id,
                    func=_job_account_warmup,
                    trigger=trigger,
                )
            except Exception as exc:
                logger.warning("Error scheduling account warmup job: %s", exc)

        if global_cfg.get("proxy_health_check_enabled"):
            job_id = "sys-proxy-pool-check"
            desired_ids.add(job_id)
            try:
                p_hours = max(1, min(72, int(global_cfg.get("proxy_health_check_interval_hours") or 6)))
                trigger = IntervalTrigger(hours=p_hours, timezone=tz)
                _upsert_scheduled_job(
                    existing_jobs,
                    job_id=job_id,
                    func=_job_proxy_pool_check,
                    trigger=trigger,
                )
            except Exception as exc:
                logger.warning("Error scheduling proxy pool health check job: %s", exc)

    # remove obsolete jobs (never prune subsystems whose source failed to load)
    for job_id in existing_ids - desired_ids:
        if any(job_id.startswith(prefix) for prefix in failed_prefixes):
            continue
        _remove_job_safely(job_id)


async def init_scheduler(sync_on_startup: bool = True) -> AsyncIOScheduler:
    global scheduler
    if scheduler is None:
        from backend.core.config import get_settings

        settings = get_settings()
        tz = _get_configured_tz()
        scheduler = AsyncIOScheduler(
            timezone=settings.timezone,
            job_defaults={
                "misfire_grace_time": 3600,  # 允许任务延迟 1 小时执行
                "coalesce": True,  # 合并积压的执行
                "max_instances": 10,  # 增加并发实例数，避免多账号任务相互阻塞
            },
        )
        scheduler.start()

        # 添加每日凌晨 3 点执行的维护任务
        scheduler.add_job(
            _job_maintenance,
            trigger=CronTrigger.from_crontab("0 3 * * *", timezone=tz),
            id="system-maintenance",
            replace_existing=True,
        )

        # 每 5 分钟回收废弃的待验证 Telegram 登录会话，防止连接与锁泄漏
        scheduler.add_job(
            _job_reap_login_sessions,
            trigger=IntervalTrigger(minutes=5, timezone=tz),
            id="system-reap-login-sessions",
            replace_existing=True,
        )

        # 每小时检查即将过期的战利品/卡密并推送提醒
        scheduler.add_job(
            _job_check_loot_expiry,
            trigger=IntervalTrigger(hours=1, timezone=tz),
            id="system-loot-expiry-check",
            replace_existing=True,
        )

        # 每 6 小时自动清理到期的临时加群记录
        scheduler.add_job(
            _job_cleanup_ephemeral_joins,
            trigger=IntervalTrigger(hours=6, timezone=tz),
            id="system-ephemeral-join-cleanup",
            replace_existing=True,
        )

        # 每 30 分钟检测代理池节点健康状态（空池时跳过）
        scheduler.add_job(
            _job_check_proxy_pool,
            trigger=IntervalTrigger(minutes=30, timezone=tz),
            id="system-proxy-pool-check",
            replace_existing=True,
        )

        if sync_on_startup:
            await sync_jobs()
            try:
                from backend.services.workflow_modules.cooldown import restore_persisted_cooldown_jobs

                restored_cd = restore_persisted_cooldown_jobs()
                if restored_cd:
                    logger.info("Scheduler: 已恢复 %d 个持久化冷却补跑任务", restored_cd)
            except Exception as exc:
                logger.warning("Scheduler: 恢复冷却补跑任务失败: %s", exc)
    return scheduler


async def _job_cleanup_ephemeral_joins() -> None:
    try:
        from backend.services.ephemeral_joins import cleanup_due_ephemeral_joins

        res = await cleanup_due_ephemeral_joins()
        if res.get("checked"):
            logger.info(
                "Ephemeral join cleanup completed: checked=%s left=%s failed=%s",
                res.get("checked"),
                res.get("left"),
                res.get("failed"),
            )
    except Exception as exc:
        logger.warning("Ephemeral join cleanup job failed: %s", exc)


async def _job_check_proxy_pool() -> None:
    try:
        from backend.services.proxy_pool import check_all_proxies

        res = await check_all_proxies()
        if res.get("checked"):
            logger.info(
                "Proxy pool health check completed: checked=%s healthy=%s dead=%s",
                res.get("checked"),
                res.get("healthy"),
                res.get("dead"),
            )
    except Exception as exc:
        logger.warning("Proxy pool health check job failed: %s", exc)


def shutdown_scheduler() -> None:
    global scheduler, _sync_lock, _sync_lock_loop
    if scheduler:
        scheduler.shutdown(wait=False)
        scheduler = None
    _sync_lock = None
    _sync_lock_loop = None


def add_or_update_sign_task_job(
    account_name: str, task_name: str, cron_expression: str, enabled: bool = True
) -> None:
    """动态添加或更新签到任务 Job"""
    global scheduler
    if not scheduler:
        return

    job_id = f"sign-{account_name}-{task_name}"

    if not enabled:
        remove_sign_task_job(account_name, task_name)
        return

    try:
        cron = cron_expression
        trigger = create_cron_trigger(cron)

        # 总是使用 replace_existing=True 来覆盖旧的
        scheduler.add_job(
            _job_run_sign_task,
            trigger=trigger,
            id=job_id,
            args=[account_name, task_name],
            replace_existing=True,
        )
        logger.info("Scheduler: 已添加/更新任务 %s -> %s", job_id, cron)
    except Exception as e:
        logger.warning("Scheduler: 添加任务 %s 失败: %s", job_id, e)


def remove_sign_task_job(account_name: str, task_name: str) -> None:
    """动态移除签到任务 Job"""
    global scheduler
    if not scheduler:
        return

    job_id = f"sign-{account_name}-{task_name}"
    try:
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)
            logger.info("Scheduler: 已移除任务 %s", job_id)
    except Exception as e:
        logger.warning("Scheduler: 移除任务 %s 失败: %s", job_id, e)

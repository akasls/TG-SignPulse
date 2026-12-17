from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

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


def _get_sync_lock() -> asyncio.Lock:
    global _sync_lock
    if _sync_lock is None:
        _sync_lock = asyncio.Lock()
    return _sync_lock


def _now_in_configured_tz() -> datetime:
    try:
        from backend.core.config import get_settings

        tz_name = str(get_settings().timezone or "").strip()
        if tz_name:
            return datetime.now(ZoneInfo(tz_name)).replace(tzinfo=None)
    except Exception:
        pass
    return datetime.now()


def _parse_clock_time(value: str):
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(value, fmt).time()
        except ValueError:
            continue
    raise ValueError(f"Invalid clock time: {value}")


def create_cron_trigger(cron_str: str) -> CronTrigger:
    """自动解析格式并创建 CronTrigger，支持 5位和6位 cron 表达式以及 HH:MM 或 HH:MM:SS"""
    if ":" in cron_str:
        parts = cron_str.split(":")
        try:
            if len(parts) == 2:
                hour, minute = parts
                cron_str = f"0 {int(minute)} {int(hour)} * * *"
            elif len(parts) == 3:
                hour, minute, second = parts
                cron_str = f"{int(second)} {int(minute)} {int(hour)} * * *"
        except ValueError:
            pass

    parts = cron_str.split()
    if len(parts) == 6:
        return CronTrigger(
            second=parts[0],
            minute=parts[1],
            hour=parts[2],
            day=parts[3],
            month=parts[4],
            day_of_week=parts[5]
        )
    return CronTrigger.from_crontab(cron_str)


async def _job_run_task(task_id: int) -> None:
    db: Session = get_session_local()()
    try:
        # 这里的查询是同步的，对于 SQLite 且任务量不大可以接受
        task = db.query(Task).filter(Task.id == task_id).first()
        if not task or not task.enabled:
            return
        # run_task_once 将被改为 async
        await run_task_once(db, task)
    finally:
        db.close()
        trim_memory()


async def _job_run_sign_task(account_name: str, task_name: str) -> None:
    """运行签到任务的 Job 包装器"""
    import asyncio
    import logging
    import random
    from datetime import datetime, timedelta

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
                    # 解析时间
                    start_time = _parse_clock_time(range_start_str)
                    end_time = _parse_clock_time(range_end_str)

                    # 转换为当前配置时区日期的 datetime
                    now = _now_in_configured_tz()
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

                    # 如果结束时间小于开始时间，假设是第二天（虽然CRON触发通常在开始时间，这里做个防御）
                    if end_dt < start_dt:
                        end_dt += timedelta(days=1)

                    # 计算总秒数
                    total_seconds = (end_dt - start_dt).total_seconds()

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
                    start_t = _parse_clock_time(start_str)
                    end_t = _parse_clock_time(end_str)
                    now = _now_in_configured_tz()
                    start_dt = now.replace(hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0)
                    end_dt = now.replace(hour=end_t.hour, minute=end_t.minute, second=0, microsecond=0)
                    if end_dt < start_dt:
                        end_dt += timedelta(days=1)
                    total_sec = (end_dt - start_dt).total_seconds()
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
        count = cleanup_old_logs(db, days=retention_days)
        logger.info("Maintenance: 已清理 %d 条数据库任务日志 (保留 %d 天)", count, retention_days)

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

        # 清理签到任务日志
        sign_service = get_sign_task_service()
        sign_service._cleanup_old_logs(retention_days)

        # 清理工作流历史日志
        try:
            from backend.services.workflows import get_workflow_service

            wf_removed = get_workflow_service().cleanup_old_runs(retention_days)
            if wf_removed:
                logger.info("Maintenance: 已清理 %d 条过期工作流历史记录", wf_removed)
        except Exception as exc:
            logger.warning("Maintenance: 清理工作流历史记录失败: %s", exc)

        # 清理内存中的过期状态与废弃的待验证登录会话
        sign_service._prune_stale_entries()
        try:
            from backend.services.telegram import get_telegram_service

            await get_telegram_service().reap_expired_login_sessions()
        except Exception as exc:
            logger.warning("Maintenance: 清理过期登录会话失败: %s", exc)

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


def _sync_jobs_locked() -> None:
    if scheduler is None:
        return
    from backend.services.sign_tasks import get_sign_task_service

    db: Session = get_session_local()()
    try:
        # 1. 同步数据库任务
        tasks = db.query(Task).filter(Task.enabled).all()
        existing_ids = {
            job.id
            for job in scheduler.get_jobs()
            if job.id.startswith("db-")
            or job.id.startswith("sign-")
            or job.id.startswith("wf-")
            or job.id.startswith("sys-")
        }
        desired_ids = set()

        for task in tasks:
            job_id = f"db-{task.id}"
            desired_ids.add(job_id)

            try:
                trigger = create_cron_trigger(task.cron)
                if job_id in existing_ids:
                    scheduler.reschedule_job(job_id, trigger=trigger)
                else:
                    scheduler.add_job(
                        _job_run_task,
                        trigger=trigger,
                        id=job_id,
                        args=[task.id],
                        replace_existing=True,
                    )
            except Exception as e:
                logger.warning("Error scheduling DB task %s: %s", task.id, e)

        # 2. 同步签到任务 (SignTask)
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
            desired_ids.add(job_id)

            if not st.get("enabled", True):
                if job_id in existing_ids:
                    scheduler.remove_job(job_id)
                continue

            if st.get("execution_mode") == "listen":
                if job_id in existing_ids:
                    scheduler.remove_job(job_id)
                continue

            try:
                trigger = create_cron_trigger(st["sign_at"])
                if st.get("execution_mode") == "range" and st.get("range_start"):
                    trigger = create_cron_trigger(st["range_start"])

                if job_id in existing_ids:
                    scheduler.reschedule_job(job_id, trigger=trigger)
                else:
                    scheduler.add_job(
                        _job_run_sign_task,
                        trigger=trigger,
                        id=job_id,
                        args=[account_name, task_name],
                        replace_existing=True,
                    )
            except Exception as e:
                logger.warning("Error scheduling sign task %s: %s", task_name, e)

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

            wf_list = get_workflow_service().list_workflows()
            for wf in wf_list:
                wf_id = str(wf.get("id") or "").strip()
                mode = str(wf.get("trigger_mode") or "manual").strip()
                if not wf_id or mode not in ("daily", "range", "interval") or not wf.get("enabled", True):
                    continue
                try:
                    if mode == "interval":
                        job_id = f"wf-{wf_id}"
                        desired_ids.add(job_id)
                        mins = normalize_interval_minutes(wf.get("interval_minutes"), 60)
                        trigger = IntervalTrigger(minutes=mins)
                        if job_id in existing_ids:
                            scheduler.reschedule_job(job_id, trigger=trigger)
                        else:
                            scheduler.add_job(
                                _job_run_workflow,
                                trigger=trigger,
                                id=job_id,
                                args=[wf_id],
                                replace_existing=True,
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
                        if dow != "*" and ":" in clock_str:
                            parts = clock_str.split(":")
                            h_val = int(parts[0])
                            m_val = int(parts[1])
                            s_val = int(parts[2]) if len(parts) >= 3 else 0
                            trigger = CronTrigger(
                                second=s_val,
                                minute=m_val,
                                hour=h_val,
                                day_of_week=dow,
                            )
                        else:
                            trigger = create_cron_trigger(clock_str)
                        if job_id in existing_ids:
                            scheduler.reschedule_job(job_id, trigger=trigger)
                        else:
                            scheduler.add_job(
                                _job_run_workflow,
                                trigger=trigger,
                                id=job_id,
                                args=[wf_id],
                                replace_existing=True,
                            )
                except Exception as exc:
                    logger.warning("Error scheduling workflow %s: %s", wf_id, exc)
        except Exception as exc:
            logger.warning("Error syncing workflow jobs: %s", exc)

        # 4. 同步系统级可选定时任务（每日汇总日报 & 账号轻巡检）
        try:
            from backend.services.config import get_config_service

            global_cfg = get_config_service().get_global_settings()
            if global_cfg.get("daily_digest_enabled"):
                digest_time = str(global_cfg.get("daily_digest_time") or "22:00").strip() or "22:00"
                job_id = "sys-daily-digest"
                desired_ids.add(job_id)
                trigger = create_cron_trigger(digest_time)
                if job_id in existing_ids:
                    scheduler.reschedule_job(job_id, trigger=trigger)
                else:
                    scheduler.add_job(
                        _job_daily_digest,
                        trigger=trigger,
                        id=job_id,
                        replace_existing=True,
                    )

            if global_cfg.get("account_health_check_enabled"):
                check_time = str(global_cfg.get("account_health_check_time") or "07:30").strip() or "07:30"
                job_id = "sys-account-health"
                desired_ids.add(job_id)
                trigger = create_cron_trigger(check_time)
                if job_id in existing_ids:
                    scheduler.reschedule_job(job_id, trigger=trigger)
                else:
                    scheduler.add_job(
                        _job_account_health_check,
                        trigger=trigger,
                        id=job_id,
                        replace_existing=True,
                    )
        except Exception as exc:
            logger.warning("Error syncing system optional jobs: %s", exc)

        # remove obsolete jobs
        for job_id in existing_ids - desired_ids:
            scheduler.remove_job(job_id)
    finally:
        db.close()


async def init_scheduler(sync_on_startup: bool = True) -> AsyncIOScheduler:
    global scheduler
    if scheduler is None:
        from backend.core.config import get_settings

        settings = get_settings()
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
            trigger=CronTrigger.from_crontab("0 3 * * *"),
            id="system-maintenance",
            replace_existing=True,
        )

        # 每 5 分钟回收废弃的待验证 Telegram 登录会话，防止连接与锁泄漏
        scheduler.add_job(
            _job_reap_login_sessions,
            trigger=IntervalTrigger(minutes=5),
            id="system-reap-login-sessions",
            replace_existing=True,
        )

        if sync_on_startup:
            await sync_jobs()
    return scheduler


def shutdown_scheduler() -> None:
    global scheduler
    if scheduler:
        scheduler.shutdown(wait=False)
        scheduler = None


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

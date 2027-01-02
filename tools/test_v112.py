"""v1.1.2 回归测试：守护状态真实判定、安装/卸载结果回传、卸载清理与校验、看门狗安全边界。"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import daemon, storage  # noqa: E402
from app import web_app as web_app_mod  # noqa: E402
from app.web_app import Api, WebApp  # noqa: E402


def _with_env(**env):
    old = {k: os.environ.get(k) for k in env}
    os.environ.update({k: v for k, v in env.items()})

    class Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    return Ctx()


def test_status_is_task_based_not_stale_evidence():
    tmp = Path(tempfile.mkdtemp(prefix="ysu_v112_status_"))
    try:
        with _with_env(YSUNET_SERVICE_DIR=str(tmp)):
            now = time.time()
            (tmp / "heartbeat.json").write_text(json.dumps({"ts": now, "pid": 999999, "version": "1.1.0"}), encoding="utf-8")
            (tmp / "status.json").write_text(json.dumps({"ts": now, "online": True}), encoding="utf-8")
            with mock.patch.object(daemon, "_task_exists", return_value=False), \
                 mock.patch.object(daemon, "_mutex_held", return_value=False):
                st = daemon.service_status()
            assert st["installed"] is False and st["running"] is False and st["orphan_running"] is False, st
            # 仅残留心跳不能冒充“已安装”
            with mock.patch.object(daemon, "_task_exists", return_value=False), \
                 mock.patch.object(daemon, "_mutex_held", return_value=True):
                st = daemon.service_status()
            assert st["installed"] is False and st["orphan_running"] is True and st["running"] is False, st
            # 有计划任务 + 互斥体 + 新鲜心跳 → 运行中
            with mock.patch.object(daemon, "_task_exists", side_effect=lambda n: n == daemon.DAEMON_TASK), \
                 mock.patch.object(daemon, "_mutex_held", return_value=True):
                st = daemon.service_status()
            assert st["installed"] is True and st["running"] is True and st["orphan_running"] is False, st
            # 有计划任务也有进程但没有心跳 → 不能报运行中（由看门狗处理）
            (tmp / "heartbeat.json").unlink()
            with mock.patch.object(daemon, "_task_exists", side_effect=lambda n: n == daemon.DAEMON_TASK), \
                 mock.patch.object(daemon, "_mutex_held", return_value=True):
                st = daemon.service_status()
            assert st["installed"] is True and st["running"] is False and st["alive"] is True, st
        print("[PASS] 守护状态：卸载后残留心跳不再显示“已安装”；运行中需同时满足计划任务+互斥体+新鲜心跳")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_action_result_and_api_feedback():
    base = Path(tempfile.mkdtemp(prefix="ysu_v112_api_"))
    try:
        user_dir = base / "user"
        with _with_env(YSUNET_USER_DIR=str(user_dir)):
            # 动作结果文件：job_id 不匹配不算完成
            p = base / "act.json"
            assert daemon.write_action_result("install", "job1", False, "未获得管理员授权", path=p)
            assert daemon.read_action_result("job1", path=p)["ok"] is False
            assert daemon.read_action_result("job2", path=p) is None
            daemon.write_action_result("uninstall", "job2", True, "后台守护已卸载", path=p)
            assert daemon.read_action_result("job2", path=p)["message"] == "后台守护已卸载"

            app = WebApp()
            app.service_sync_enabled = False
            app.store = storage.ConfigStore(user_dir)
            app.cfg = app.store.load()
            app.cfg["daemon_enabled"] = True
            app.cfg["save_password"] = False
            assert app.store.save(app.cfg)
            api = Api(app)

            launched = []
            installed = {"installed": True, "running": False, "alive": False, "orphan_running": False,
                         "task_installed": True, "config_ok": False}
            with mock.patch.object(web_app_mod, "_daemon_info", lambda: dict(installed)), \
                 mock.patch.object(web_app_mod, "_launch_elevated",
                                   lambda flag, job="", user_dir="": (launched.append((flag, job, user_dir)) or True)):
                res = api.uninstall_daemon()
                assert res["ok"] and res["pending"] and res["job_id"], res
                assert launched[0][0] == "--uninstall-service" and launched[0][1] == res["job_id"], launched
                assert launched[0][2] == str(user_dir), launched
                assert api.daemon_action(res["job_id"]) == {"state": "pending"}
                # 提权子进程写回执行结果
                assert daemon.write_action_result("uninstall", res["job_id"], True, "后台守护已卸载：已清理")
                done = api.daemon_action(res["job_id"])
                assert done["state"] == "done" and done["ok"] is True and "已清理" in done["message"], done
                assert app.cfg["daemon_enabled"] is False
                saved = json.loads((user_dir / "gui_config.json").read_text(encoding="utf-8"))
                assert saved["daemon_enabled"] is False, saved

                # 管理员确认被取消：不再声称已发起成功
                with mock.patch.object(web_app_mod, "_launch_elevated", lambda *a, **k: False):
                    r = api.install_daemon()
                    assert r["ok"] is False and "管理员权限" in r["message"], r
                    r = api.uninstall_daemon()
                    assert r["ok"] is False and "管理员权限" in r["message"], r

            # 未安装时卸载：直接返回无需卸载，不触发 UAC
            with mock.patch.object(web_app_mod, "_daemon_info",
                                   lambda: {"installed": False, "running": False, "orphan_running": False}), \
                 mock.patch.object(web_app_mod, "_launch_elevated", side_effect=AssertionError("不应提权")):
                r = api.uninstall_daemon()
                assert r["ok"] and r["pending"] is False and "未安装" in r["message"], r

            # daemon_status 校正内存/磁盘上的过期 daemon_enabled 标记
            app.service_sync_enabled = True
            app.cfg["daemon_enabled"] = True
            assert app.store.save(app.cfg)
            with mock.patch.object(web_app_mod, "_daemon_info",
                                   lambda: {"installed": False, "running": False, "orphan_running": False}):
                api.daemon_status()
            assert app.cfg["daemon_enabled"] is False
            saved = json.loads((user_dir / "gui_config.json").read_text(encoding="utf-8"))
            assert saved["daemon_enabled"] is False
        print("[PASS] 安装/卸载回传：pending→done 结果可见、UAC 取消有明确失败、卸载后清除 daemon_enabled")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_uninstall_service_cleanup_and_failure():
    base = Path(tempfile.mkdtemp(prefix="ysu_v112_uninst_"))
    try:
        svc = base / "svc"
        user = base / "user"
        svc.mkdir(parents=True)
        user.mkdir(parents=True)
        for name in ("heartbeat.json", "status.json", "state.json", "trigger", "gui_config.json", "credentials.dat"):
            (svc / name).write_text("{}", encoding="utf-8")
        with _with_env(YSUNET_SERVICE_DIR=str(svc), YSUNET_USER_DIR=str(user)):
            store = storage.ConfigStore()
            cfg = store.load()
            cfg["daemon_enabled"] = True
            assert store.save(cfg)

            common = dict(
                is_admin=lambda: True,
                _run_powershell=lambda *a, **k: (True, ""),
                _append_log=lambda *a, **k: None,
            )
            # 1) 开始时有守护任务；/Delete 之后任务消失 → 成功并清理文件、复位用户标记
            flags = {"deleted": False}

            def fake_tasks_ok(*a, **k):
                if "/Delete" in (a[0] if a else []):
                    flags["deleted"] = True
                return (True, "")

            def fake_task_exists(name):
                return (not flags["deleted"]) and name == daemon.DAEMON_TASK

            with mock.patch.multiple(daemon, **common), \
                 mock.patch.object(daemon, "_run_schtasks", fake_tasks_ok), \
                 mock.patch.object(daemon, "_stop_daemon_processes", lambda *a, **k: (True, [12345])), \
                 mock.patch.object(daemon, "_task_exists", fake_task_exists), \
                 mock.patch.object(daemon, "_mutex_held", return_value=False):
                ok, msg = daemon.uninstall_service()
            assert ok and "已卸载" in msg, (ok, msg)
            for name in ("heartbeat.json", "status.json", "state.json", "trigger", "gui_config.json", "credentials.dat"):
                assert not (svc / name).exists(), name
            cfg2 = storage.ConfigStore().load()
            assert cfg2["daemon_enabled"] is False

            # 2) 任务删不掉 → 必须返回失败，不能假报成功
            (svc / "credentials.dat").write_text("{}", encoding="utf-8")
            with mock.patch.multiple(daemon, **common), \
                 mock.patch.object(daemon, "_run_schtasks", lambda *a, **k: (True, "")), \
                 mock.patch.object(daemon, "_stop_daemon_processes", lambda *a, **k: (True, [12345])), \
                 mock.patch.object(daemon, "_task_exists", side_effect=lambda n: n == daemon.DAEMON_TASK), \
                 mock.patch.object(daemon, "_mutex_held", return_value=False):
                ok, msg = daemon.uninstall_service()
            assert not ok and "卸载未完成" in msg and "YSUNetLogin-Daemon" in msg, (ok, msg)
            assert (svc / "credentials.dat").exists(), "卸载失败时不应清除凭据"

            # 3) 非管理员 → 明确提示
            with mock.patch.object(daemon, "is_admin", lambda: False):
                ok, msg = daemon.uninstall_service()
            assert not ok and "管理员权限" in msg, (ok, msg)
        print("[PASS] 卸载校验：任务已删才成功并清理凭据/状态；任务残留返回失败；非管理员明确拒绝")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_watchdog_guards():
    tmp = Path(tempfile.mkdtemp(prefix="ysu_v112_wd_"))
    try:
        with _with_env(YSUNET_SERVICE_DIR=str(tmp)):
            calls, killed = [], []
            with mock.patch.object(daemon, "_task_exists", return_value=False), \
                 mock.patch.object(daemon, "_run_schtasks", lambda a, **k: (calls.append(a) or (True, ""))), \
                 mock.patch.object(daemon, "_kill_pid", lambda p: killed.append(p)), \
                 mock.patch.object(daemon, "_append_log", lambda *a, **k: None):
                assert daemon.run_watchdog() == 0
            assert not calls and not killed, ("无守护任务时看门狗不应动作", calls, killed)

            (tmp / "heartbeat.json").write_text(json.dumps({"ts": time.time() - 999, "pid": 4321}), encoding="utf-8")
            with mock.patch.object(daemon, "_task_exists", return_value=True), \
                 mock.patch.object(daemon, "_run_schtasks", lambda a, **k: (calls.append(a) or (True, ""))), \
                 mock.patch.object(daemon, "_mutex_held", return_value=True), \
                 mock.patch.object(daemon, "_find_daemon_pids", return_value=[4321]), \
                 mock.patch.object(daemon, "_kill_pid", lambda p: (killed.append(p) or True)), \
                 mock.patch.object(daemon, "_append_log", lambda *a, **k: None):
                assert daemon.run_watchdog() == 0
            assert killed == [4321] and any("/Run" in c for c in calls), (killed, calls)
        print("[PASS] 看门狗：守护任务缺失时不拉起孤儿进程；心跳过期时结束旧进程并重启任务")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_task_script_v112():
    script = daemon._task_script(r"C:\A B\YSUNetLogin.exe", "--daemon", r"C:\A B\YSUNetLogin.exe", "--watchdog")
    for needle in ("Unregister-ScheduledTask", "RepetitionDuration (New-TimeSpan -Days 3650)",
                   "$triggerW2.Delay = 'PT3M'", "-Trigger @($triggerW1, $triggerW2)",
                   "Start-ScheduledTask -TaskName 'YSUNetLogin-Daemon'"):
        assert needle in script, needle
    assert "Start-ScheduledTask -TaskName 'YSUNetLogin-Watchdog'" not in script
    print("[PASS] 任务脚本：注册前清理旧任务、看门狗不再随安装立即执行、增加开机延迟触发与 10 年重复期")


if __name__ == "__main__":
    test_status_is_task_based_not_stale_evidence()
    test_action_result_and_api_feedback()
    test_uninstall_service_cleanup_and_failure()
    test_watchdog_guards()
    test_task_script_v112()
    print("ALL V1.1.2 TESTS PASSED")

"""运维命令：按保留期清理问答日志（python -m app.purge_logs --days 180）。"""
import sys

from . import config, db

if __name__ == "__main__":
    days = config.LOG_RETENTION_DAYS
    if "--days" in sys.argv:
        days = int(sys.argv[sys.argv.index("--days") + 1])
    print("purged:", db.purge_query_logs(days))

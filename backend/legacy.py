"""Opt-in import from the former Telegram tracker's read-only JSON export."""
import json
from pathlib import Path


def import_telegram(path, queue):
    rows = json.loads(path.read_text())
    if not isinstance(rows, list):
        raise ValueError("旧 Telegram 任务文件必须是数组")
    for row in rows:
        if not isinstance(row, dict) or row.get('download_type', 'file') != 'file':
            continue
        try:
            chat = int(row['user_id'])
            message = int(row['message_id'])
        except (KeyError, TypeError, ValueError):
            continue
        if chat <= 0 or message <= 0:
            continue
        name = Path(row.get('new_filename') or row.get('filename') or row.get('initial_filename') or str(message)).name
        done = row.get('status') == 'completed'
        # Never auto-replay old private messages. A retry must be requested by the user.
        task = dict(id=f'tg-{chat}-{message}', source='Telegram', chat_id=chat, message_id=message,
                    title=name, filename=name if done else '', url='', format='', speed='', eta='',
                    createdAt=str(row.get('download_date') or queue.now()),
                    progress=100 if done else 0, status='completed' if done else 'cancelled',
                    log=[] if done else ['已导入旧任务，可手动重试'])
        with queue.connect() as db:
            db.execute('INSERT OR IGNORE INTO tasks VALUES (?,?)', (task['id'], json.dumps(task)))

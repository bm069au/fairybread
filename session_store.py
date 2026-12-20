"""Named local conversations and logical projects, independent of UI and permanent memory."""
import json
import os
from pathlib import Path
import threading
import time
from uuid import uuid4

from context_service import ContextService, normalize_message_entry

_INDEX_LOCKS_GUARD = threading.Lock()
_INDEX_PATH_LOCKS: dict[str, threading.RLock] = {}


def _get_index_path_lock(index_path: Path) -> threading.RLock:
    try:
        key = str(index_path.resolve()).lower()
    except OSError:
        key = str(index_path).lower()
    with _INDEX_LOCKS_GUARD:
        lock = _INDEX_PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _INDEX_PATH_LOCKS[key] = lock
        return lock


class SessionStore:
    def __init__(self, root: Path | None = None):
        if root is not None:
            self.root = Path(root)
        else:
            try:
                from palace_config import get_palace_data_root
                self.root = get_palace_data_root()
            except Exception:
                self.root = Path(os.environ.get('LOCALAPPDATA') or str(Path.home())) / 'Palace'
        self._lock = threading.RLock()
        self._deleted_session_ids: set[str] = set()
        self._deleted_project_ids: set[str] = set()
        self.index_path = self.root / 'conversations.json'
        with _get_index_path_lock(self.index_path):
            if self.index_path.exists():
                try:
                    self.data = json.loads(self.index_path.read_text(encoding='utf-8-sig'))
                    self._validate()
                except (json.JSONDecodeError, OSError, UnicodeDecodeError, ValueError):
                    self._recover_corrupt_index()
            else:
                self.data = {
                    'selected': None,
                    'selected_project': None,
                    'projects': [],
                    'sessions': [],
                }
                if (self.root / 'session_context.jsonl').exists():
                    self.data['sessions'].append({'id': 'legacy', 'title': 'Earlier Palace conversation', 'project_id': None})
                    self.data['selected'] = 'legacy'
                else:
                    self._add()
                self.save()

    def _recover_corrupt_index(self):
        """Back up a damaged conversation index and rebuild from sessions files."""
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns()}"
        backup_path = self.index_path.with_name(f'{self.index_path.name}.corrupt-{stamp}')
        try:
            self.index_path.replace(backup_path)
        except OSError:
            try:
                backup_path.write_bytes(self.index_path.read_bytes())
            except OSError:
                pass

        self.data = {
            'selected': None,
            'selected_project': None,
            'projects': [],
            'sessions': [],
        }
        sessions_dir = self.root / 'sessions'
        if sessions_dir.is_dir():
            for session_path in sorted(sessions_dir.glob('*.jsonl')):
                session_id = session_path.stem
                if not self._is_hex32(session_id):
                    continue
                self.data['sessions'].append({
                    'id': session_id,
                    'title': 'Recovered conversation',
                    'project_id': None,
                })
        if self.data['sessions']:
            self.data['selected'] = self.data['sessions'][0]['id']
        elif (self.root / 'session_context.jsonl').exists():
            self.data['sessions'].append({
                'id': 'legacy',
                'title': 'Earlier Palace conversation',
                'project_id': None,
            })
            self.data['selected'] = 'legacy'
        else:
            self._add()
        self._validate()
        self.save()

    @staticmethod
    def _is_hex32(value: str) -> bool:
        return isinstance(value, str) and len(value) == 32 and all(c in '0123456789abcdef' for c in value)

    def _validate(self):
        if not isinstance(self.data, dict) or not isinstance(self.data.get('sessions'), list):
            raise ValueError('Conversation list is damaged; it has been left untouched.')
        projects = self.data.get('projects', [])
        if not isinstance(projects, list):
            raise ValueError('Project list is damaged; it has been left untouched.')
        project_ids = []
        for proj in projects:
            if not isinstance(proj, dict):
                raise ValueError('Invalid project entry.')
            pid = proj.get('id', '')
            if not self._is_hex32(pid) or not isinstance(proj.get('name'), str) or not proj['name'].strip() or pid in project_ids:
                raise ValueError('Invalid project identifier or name.')
            project_ids.append(pid)
        selected_project = self.data.get('selected_project')
        if selected_project is not None and selected_project not in project_ids:
            raise ValueError('Selected project is missing.')
        if isinstance(self.data.get('sidebar_expanded_projects'), list):
            valid_p_set = set(project_ids)
            self.data['sidebar_expanded_projects'] = [
                pid for pid in dict.fromkeys(str(x) for x in self.data['sidebar_expanded_projects'])
                if pid in valid_p_set
            ]
        elif 'sidebar_expanded_projects' in self.data:
            self.data['sidebar_expanded_projects'] = []
        if 'sidebar_idle_expanded' in self.data:
            self.data['sidebar_idle_expanded'] = bool(self.data.get('sidebar_idle_expanded'))

        ids = []
        for item in self.data['sessions']:
            if not isinstance(item, dict):
                raise ValueError('Invalid conversation entry.')
            key = item.get('id', '')
            if key != 'legacy' and not self._is_hex32(key):
                raise ValueError('Invalid conversation identifier.')
            if not isinstance(item.get('title'), str) or key in ids:
                raise ValueError('Invalid conversation title or duplicate identifier.')
            _session_title = item.get('title', '')
            _session_title_low = _session_title.strip().lower()
            if (
                _session_title_low.startswith('/code [post-reboot continuation')
                or _session_title_low.startswith('[post-reboot continuation')
            ):
                item['title'] = '⚡ Post-Reboot Recovery Check'
            pid = item.get('project_id')
            if pid is not None and pid not in project_ids:
                raise ValueError('Conversation references an unknown project.')
            ids.append(key)
        if self.data.get('selected') not in ids:
            raise ValueError('Selected conversation is missing.')

    @property
    def projects(self) -> list[dict]:
        return self.data.setdefault('projects', [])

    @property
    def selected_project(self) -> str | None:
        return self.data.get('selected_project')

    @property
    def sessions(self):
        return self.data['sessions']

    @property
    def selected(self):
        return self.data['selected']

    def sessions_for_project(self, project_id: str | None = None) -> list[dict]:
        with self._lock:
            if project_id is None:
                return list(self.sessions)
            return [
                item for item in self.sessions
                if item.get('project_id') == project_id
            ]

    def pinned_sessions(self) -> list[dict]:
        with self._lock:
            return [
                item for item in self.sessions
                if bool(item.get('pinned', False))
            ]

    def toggle_pin(self, session_id: str) -> bool:
        with self._lock:
            new_state = None
            for item in self.sessions:
                if item['id'] == session_id:
                    new_state = not bool(item.get('pinned', False))
                    item['pinned'] = new_state
                    break
            if new_state is None:
                raise ValueError('Unknown conversation.')
        self.save()
        return new_state

    def create_project(self, name: str, folder: str | None = None) -> str:
        clean_name = ' '.join((name or '').split())[:65]
        if not clean_name:
            raise ValueError('Enter a project name.')
        with self._lock:
            project_id = uuid4().hex
            proj_entry: dict = {'id': project_id, 'name': clean_name}
            if folder:
                proj_entry['folder'] = self._validate_folder_path(folder)
            self.projects.insert(0, proj_entry)
            self.data['selected_project'] = project_id
            self._add(project_id=project_id)
        self.save()
        return project_id

    @staticmethod
    def _validate_folder_path(folder_path: str) -> str:
        raw = (folder_path or '').strip()
        if not raw:
            return ''
        p = Path(raw).resolve()
        drive = p.drive.upper()
        if drive.startswith('M:'):
            raise PermissionError('M: drive is strictly off-limits for Palace project attachments.')
        return str(p)

    def set_project_folder(self, project_id: str, folder_path: str | None) -> str:
        """Attach or detach a local folder to an existing project after creation."""
        for proj in self.projects:
            if proj['id'] == project_id:
                if folder_path and folder_path.strip():
                    clean_folder = self._validate_folder_path(folder_path)
                    proj['folder'] = clean_folder
                else:
                    proj.pop('folder', None)
                    clean_folder = ''
                self.save()
                return clean_folder
        raise ValueError('Unknown project.')

    def get_project_folder(self, project_id: str | None = None) -> str:
        target = self.selected_project if project_id is None else project_id
        if not target:
            return ''
        for proj in self.projects:
            if proj['id'] == target:
                return str(proj.get('folder') or '')
        return ''

    def select_project(self, project_id: str | None):
        if project_id is not None and project_id not in {p['id'] for p in self.projects}:
            raise ValueError('Unknown project.')
        self.data['selected_project'] = project_id
        matching = self.sessions_for_project(project_id)
        if matching:
            if self.selected not in {item['id'] for item in matching}:
                self.data['selected'] = matching[0]['id']
        else:
            self._add(project_id=project_id)
        self.save()

    def assign_session_project(self, session_id: str, project_id: str | None):
        if project_id is not None and project_id not in {p['id'] for p in self.projects}:
            raise ValueError('Unknown project.')
        for item in self.sessions:
            if item['id'] == session_id:
                item['project_id'] = project_id
                self.save()
                return
        raise ValueError('Unknown conversation.')

    def get_sidebar_expansion(self) -> tuple[bool, set[str]]:
        valid_proj_ids = {p['id'] for p in self.projects}
        idle_exp = bool(self.data.get('sidebar_idle_expanded', False))
        raw_projs = self.data.get('sidebar_expanded_projects') or []
        if not isinstance(raw_projs, list):
            raw_projs = []
        proj_exp = {str(pid) for pid in raw_projs if str(pid) in valid_proj_ids}
        return idle_exp, proj_exp

    def set_sidebar_expansion(
        self,
        *,
        idle_expanded: bool | None = None,
        expanded_projects: set[str] | list[str] | None = None,
    ) -> None:
        valid_proj_ids = {p['id'] for p in self.projects}
        if idle_expanded is not None:
            self.data['sidebar_idle_expanded'] = bool(idle_expanded)
        if expanded_projects is not None:
            self.data['sidebar_expanded_projects'] = sorted(
                {str(pid) for pid in expanded_projects if str(pid) in valid_proj_ids}
            )
        self.save()

    def reorder_and_assign_sessions(self, ordered_entries: list[tuple[str, str | None]]) -> None:
        """Persist a new conversation order and project_id assignments from sidebar drag-and-drop."""
        valid_proj_ids = {p['id'] for p in self.projects}
        by_id = {item['id']: item for item in self.sessions}
        new_list: list[dict] = []
        seen: set[str] = set()
        for sid, pid in ordered_entries:
            if sid in by_id and sid not in seen:
                entry = by_id[sid]
                entry['project_id'] = pid if (pid and pid in valid_proj_ids) else None
                new_list.append(entry)
                seen.add(sid)
        for item in self.sessions:
            if item['id'] not in seen:
                new_list.append(item)
        self.data['sessions'] = new_list
        self.save()

    def save(self):
        path_lock = _get_index_path_lock(self.index_path)
        inst_lock = getattr(self, '_lock', None)
        with path_lock:
            if inst_lock is not None:
                inst_lock.acquire()
            try:
                self._save_locked()
            finally:
                if inst_lock is not None:
                    inst_lock.release()

    def _save_locked(self):
        self.root.mkdir(parents=True, exist_ok=True)
        if self.index_path.exists():
            try:
                disk_data = json.loads(self.index_path.read_text(encoding='utf-8-sig'))
                if isinstance(disk_data, dict):
                    local_proj_ids = {
                        p.get('id') for p in self.data.get('projects', []) if isinstance(p, dict)
                    }
                    for dp in disk_data.get('projects', []):
                        if (
                            isinstance(dp, dict)
                            and self._is_hex32(dp.get('id', ''))
                            and isinstance(dp.get('name'), str)
                            and dp['name'].strip()
                            and dp['id'] not in local_proj_ids
                            and dp['id'] not in self._deleted_project_ids
                        ):
                            self.data.setdefault('projects', []).append(dp)
                            local_proj_ids.add(dp['id'])

                    local_sess_ids = {
                        s.get('id') for s in self.data.get('sessions', []) if isinstance(s, dict)
                    }
                    for ds in disk_data.get('sessions', []):
                        if not isinstance(ds, dict):
                            continue
                        sid = ds.get('id', '')
                        if (
                            (sid == 'legacy' or self._is_hex32(sid))
                            and isinstance(ds.get('title'), str)
                            and sid not in local_sess_ids
                            and sid not in self._deleted_session_ids
                        ):
                            ds_pid = ds.get('project_id')
                            if ds_pid is None or (ds_pid in local_proj_ids and ds_pid not in self._deleted_project_ids):
                                self.data.setdefault('sessions', []).append(ds)
                                local_sess_ids.add(sid)
            except (OSError, ValueError):
                pass
        temporary = self.index_path.with_name(f'.conversations-{uuid4().hex}.tmp')
        try:
            payload = json.dumps(self.data, ensure_ascii=False, indent=2)
            with temporary.open('w', encoding='utf-8') as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            temporary.replace(self.index_path)
        finally:
            temporary.unlink(missing_ok=True)

    def _add(self, project_id: str | None = None):
        key = uuid4().hex
        resolved_project = self.selected_project if project_id is None else project_id
        self.sessions.insert(
            0,
            {
                'id': key,
                'title': 'New conversation',
                'project_id': resolved_project,
            }
        )
        self.data['selected'] = key
        return key

    def create(self, project_id: str | None = None):
        key = self._add(project_id=project_id)
        self.save()
        return key

    def create_background_session(
        self,
        project_id: str | None = None,
        title: str = 'New conversation',
    ) -> str:
        """Create a session without switching `self.selected` or inheriting selected_project."""
        key = uuid4().hex
        valid_proj_ids = {p['id'] for p in self.projects}
        resolved_project = project_id if (project_id and project_id in valid_proj_ids) else None
        clean_title = ' '.join(str(title or 'New conversation').split())[:90] or 'New conversation'
        self.sessions.insert(
            0,
            {
                'id': key,
                'title': clean_title,
                'project_id': resolved_project,
            },
        )
        self.save()
        return key

    def select(self, key):
        target = None
        for item in self.sessions:
            if item['id'] == key:
                target = item
                break
        if target is None:
            raise ValueError('Unknown conversation.')
        self.data['selected'] = key
        if 'project_id' in target:
            self.data['selected_project'] = target.get('project_id')
        self.save()

    def session_relative_age(self, key: str) -> str:
        """Return compact Antigravity-style relative age ('now', '2m', '3h', '5d')."""
        try:
            ctx = self.context(key)
            if not ctx.path.exists():
                return 'now'
            delta = max(0.0, time.time() - ctx.path.stat().st_mtime)
            if delta < 60:
                return 'now'
            mins = int(delta // 60)
            if mins < 60:
                return f'{mins}m'
            hours = int(mins // 60)
            if hours < 24:
                return f'{hours}h'
            days = int(hours // 24)
            return f'{days}d'
        except Exception:
            return ''

    def rename_from_question(self, key, question):
        q_raw = str(question or '')
        if '[post-reboot continuation' in q_raw.lower():
            marker = 'for user request: "'
            idx = q_raw.lower().find(marker)
            extracted = ''
            if idx != -1:
                start = idx + len(marker)
                end = q_raw.find('"', start)
                if end != -1:
                    extracted = q_raw[start:end].strip()
            if not extracted or '[post-reboot continuation' in extracted.lower():
                return
            question = extracted
        for item in self.sessions:
            if item['id'] == key and item['title'] == 'New conversation':
                item['title'] = ' '.join(str(question or '').split())[:65] or 'Conversation'
                self.save()
                break

    def context(self, key):
        if key not in {item['id'] for item in self.sessions}:
            raise ValueError('Unknown conversation.')
        path = self.root / 'session_context.jsonl' if key == 'legacy' else self.root / 'sessions' / f'{key}.jsonl'
        return ContextService(path, session_id=key)

    def messages(self, key):
        ctx = self.context(key)
        path = ctx.path
        if not path.exists():
            return []
        messages = []
        seq = 1
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if not isinstance(entry, dict) or entry.get('role') not in {'user', 'assistant'} or not isinstance(entry.get('content'), str):
                raise ValueError('Conversation history is damaged; it has been left untouched.')
            messages.append(
                normalize_message_entry(
                    entry,
                    default_session_id=key,
                    default_sequence=seq,
                )
            )
            seq += 1
        return messages

    def get_cost_ledger(self, key: str) -> dict:
        for item in self.sessions:
            if item.get('id') == key:
                raw = item.get('cost_ledger')
                return dict(raw) if isinstance(raw, dict) else {}
        return {}

    def save_cost_ledger(self, key: str, ledger: dict) -> None:
        if not isinstance(ledger, dict):
            return
        for item in self.sessions:
            if item.get('id') == key:
                item['cost_ledger'] = dict(ledger)
                self.save()
                return

    def rename_session(self, session_id: str, new_title: str) -> str:
        clean = ' '.join((new_title or '').split())[:65]
        if not clean:
            raise ValueError('Enter a conversation title.')
        for item in self.sessions:
            if item.get('id') == session_id:
                item['title'] = clean
                self.save()
                return clean
        raise ValueError('Unknown conversation.')

    def set_unread(self, session_id: str, unread: bool = True) -> bool:
        for item in self.sessions:
            if item.get('id') == session_id:
                state = bool(unread)
                item['unread'] = state
                self.save()
                return state
        raise ValueError('Unknown conversation.')

    def set_archived(self, session_id: str, archived: bool = True) -> bool:
        for item in self.sessions:
            if item.get('id') == session_id:
                state = bool(archived)
                item['archived'] = state
                self.save()
                return state
        raise ValueError('Unknown conversation.')

    def duplicate_session(self, session_id: str) -> str:
        src = None
        for item in self.sessions:
            if item.get('id') == session_id:
                src = item
                break
        if src is None:
            raise ValueError('Unknown conversation.')
        src_path = self.context(session_id).path
        new_key = uuid4().hex
        base_title = str(src.get('title') or 'Conversation').strip()
        copy_title = f"{base_title[:58]} (Copy)"[:65]
        new_entry = {
            'id': new_key,
            'title': copy_title,
            'project_id': src.get('project_id'),
            'pinned': False,
            'archived': False,
            'unread': False,
        }
        if isinstance(src.get('cost_ledger'), dict):
            new_entry['cost_ledger'] = {}
        self.sessions.insert(0, new_entry)
        self.data['selected'] = new_key
        if 'project_id' in new_entry:
            self.data['selected_project'] = new_entry.get('project_id')
        new_path = self.root / 'sessions' / f'{new_key}.jsonl'
        new_path.parent.mkdir(parents=True, exist_ok=True)
        if src_path.exists():
            out_lines: list[str] = []
            for raw_line in src_path.read_text(encoding='utf-8').splitlines():
                if not raw_line.strip():
                    continue
                try:
                    rec = json.loads(raw_line)
                    if isinstance(rec, dict):
                        rec['session_id'] = new_key
                        out_lines.append(json.dumps(rec, ensure_ascii=False))
                    else:
                        out_lines.append(raw_line)
                except ValueError:
                    out_lines.append(raw_line)
            if out_lines:
                new_path.write_text('\n'.join(out_lines) + '\n', encoding='utf-8')
        self.save()
        return new_key

    def delete_session(self, session_id: str, *, delete_history: bool = True) -> str:
        target = None
        for item in self.sessions:
            if item.get('id') == session_id:
                target = item
                break
        if target is None:
            raise ValueError('Unknown conversation.')
        hist_path = self.context(session_id).path
        target_proj = target.get('project_id')
        self._deleted_session_ids.add(session_id)
        self.data['sessions'] = [s for s in self.sessions if s.get('id') != session_id]
        if delete_history and hist_path.exists():
            try:
                hist_path.unlink()
            except OSError:
                pass
        if not self.sessions:
            self._add(project_id=target_proj)
        elif self.data.get('selected') == session_id or self.data.get('selected') not in {s.get('id') for s in self.sessions}:
            replacement = (
                next((s for s in self.sessions if s.get('project_id') == target_proj and not s.get('archived')), None)
                or next((s for s in self.sessions if not s.get('archived')), None)
                or self.sessions[0]
            )
            self.data['selected'] = replacement['id']
            self.data['selected_project'] = replacement.get('project_id')
        self.save()
        return str(self.data['selected'])

    def rename_project(self, project_id: str, new_name: str) -> str:
        clean = ' '.join((new_name or '').split())[:65]
        if not clean:
            raise ValueError('Enter a project name.')
        for proj in self.projects:
            if proj.get('id') == project_id:
                proj['name'] = clean
                self.save()
                return clean
        raise ValueError('Unknown project.')

    def delete_project(self, project_id: str, *, move_sessions_to_unassigned: bool = True) -> str | None:
        if not any(p.get('id') == project_id for p in self.projects):
            raise ValueError('Unknown project.')
        self._deleted_project_ids.add(project_id)
        self.data['projects'] = [p for p in self.projects if p.get('id') != project_id]
        if isinstance(self.data.get('sidebar_expanded_projects'), list):
            self.data['sidebar_expanded_projects'] = [
                pid for pid in self.data['sidebar_expanded_projects'] if pid != project_id
            ]
        if move_sessions_to_unassigned:
            for item in self.sessions:
                if item.get('project_id') == project_id:
                    item['project_id'] = None
        else:
            removed_paths: list[Path] = []
            kept_sessions: list[dict] = []
            for item in self.sessions:
                if item.get('project_id') == project_id:
                    sid = item.get('id', '')
                    if sid:
                        self._deleted_session_ids.add(sid)
                        removed_paths.append(
                            self.root / 'session_context.jsonl'
                            if sid == 'legacy'
                            else self.root / 'sessions' / f'{sid}.jsonl'
                        )
                else:
                    kept_sessions.append(item)
            self.data['sessions'] = kept_sessions
            for hp in removed_paths:
                try:
                    if hp.exists():
                        hp.unlink()
                except OSError:
                    pass
            if not self.sessions:
                self._add(project_id=None)

        if self.data.get('selected_project') == project_id:
            self.data['selected_project'] = None
        valid_ids = {s.get('id') for s in self.sessions}
        if self.data.get('selected') not in valid_ids:
            replacement = next((s for s in self.sessions if not s.get('archived')), None) or self.sessions[0]
            self.data['selected'] = replacement['id']
            self.data['selected_project'] = replacement.get('project_id')
        self.save()
        return self.data.get('selected')

"""
Flask application factory
"""
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager

# Initialize extensions
db = SQLAlchemy()
login_manager = LoginManager()

def create_app():
    """Create and configure the Flask application"""
    # Get the parent directory (project root) since this file is in app/
    import os
    basedir = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
    
    # Create Flask app with correct template and static folders
    app = Flask(__name__,
                template_folder=os.path.join(basedir, 'templates'),
                static_folder=os.path.join(basedir, 'static'))
    
    # Load configuration
    from dotenv import load_dotenv
    from app.config import Config, ENV_PATH, build_database_uri
    load_dotenv(ENV_PATH, override=True)
    app.config.from_object(Config)
    app.config['SQLALCHEMY_DATABASE_URI'] = build_database_uri()
    
    # Initialize extensions with app
    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Please log in to access this page.'
    from app.i18n import t as _i18n_t
    login_manager.localize_callback = _i18n_t
    
    # User loader for Flask-Login. The id is "<user id>:<session_version>";
    # a bumped version, a disabled account or a pre-version cookie logs out.
    from app.models import User
    @login_manager.user_loader
    def load_user(user_id):
        uid, sep, version = str(user_id).partition(':')
        if not sep:
            return None
        try:
            uid, version = int(uid), int(version)
        except ValueError:
            return None
        user = db.session.get(User, uid)
        if user is None or not user.is_active or (user.session_version or 0) != version:
            return None
        return user
    
    # Register blueprints
    from app.auth import auth_bp
    from app.dashboard import dashboard_bp
    from app.admin import admin_bp
    from app.generator import generator_bp
    from app.user import user_bp
    from app.toolbox import toolbox_bp
    from app.pwa import pwa_bp
    from app.files import files_bp
    from app.subject_ai import subject_ai_bp
    from app.restore_points import restore_points_bp
    from app.i18n import i18n_bp, template_globals as _i18n_globals
    from app.sso import sso_bp
    from app.sms_admin import sms_admin_bp
    from app.account_admin import account_admin_bp
    from app.groups_admin import groups_admin_bp
    from app.agent_mcp import agent_mcp_bp
    from app.review import review_bp
    from app.support_requests import support_requests_bp
    from app.chat_links import chat_links_admin_bp, chat_links_public_bp
    from app import csrf, web_security

    web_security.init_app(app)
    csrf.init_app(app)
    app.register_blueprint(sso_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(sms_admin_bp)
    app.register_blueprint(account_admin_bp)
    app.register_blueprint(groups_admin_bp)
    app.register_blueprint(generator_bp)
    app.register_blueprint(user_bp)
    app.register_blueprint(toolbox_bp)
    app.register_blueprint(pwa_bp)
    app.register_blueprint(files_bp)
    app.register_blueprint(subject_ai_bp)
    app.register_blueprint(restore_points_bp)
    app.register_blueprint(i18n_bp)
    app.register_blueprint(agent_mcp_bp)
    app.register_blueprint(review_bp)
    app.register_blueprint(support_requests_bp)
    app.register_blueprint(chat_links_admin_bp)
    app.register_blueprint(chat_links_public_bp)

    # UI language / taxonomy display mode (cookies) and the `t()` /
    # `tax_name()` helpers for every template (docs/modules/i18n.md).
    app.context_processor(_i18n_globals)

    # Expose the canonical asset-version list to every template (including
    # viewer.html, which does not extend base.html). Templates build their
    # version UIs from these instead of re-hardcoding EN/CH/BI/ENO/CHO.
    # The default priority follows the device's paper-language cookie.
    @app.context_processor
    def _inject_versions():
        from app.utils import VERSIONS, VERSION_LABELS
        from app.i18n import paper_lang, paper_version_priority
        return {
            'OQB_VERSIONS': VERSIONS,
            'OQB_VERSION_LABELS': VERSION_LABELS,
            'OQB_DEFAULT_VERSION_PRIORITY': paper_version_priority(paper_lang()),
        }
    
    # API callers get the JSON permission envelope instead of the HTML 403 page.
    from app import authz as _authz

    @app.errorhandler(403)
    def _forbidden(exc):
        if _authz.wants_json():
            from flask import jsonify
            return jsonify(_authz.deny_payload(
                _i18n_t('You do not have permission to do that.'))), 403
        return exc

    # Account-state / SMS sign-in columns first: User queries select them.
    # A failure is logged and keeps SMS sign-in off (docs/modules/sms-sso.md).
    with app.app_context():
        from app import sso_schema as _sso_schema
        try:
            app.config['SMS_SCHEMA_READY'] = _sso_schema.apply_sso_patches(db.engine, app.logger)
        except Exception:
            app.logger.exception('sso_schema patches failed')
            app.config['SMS_SCHEMA_READY'] = False
        if app.config['SMS_SCHEMA_READY']:
            # Live issuer (enabled, primary, no key) + workshop (disabled);
            # inserted only if absent, never updated.
            from app import sms_trust as _sms_trust
            try:
                _sms_trust.seed_defaults()
            except Exception:
                db.session.rollback()
                app.logger.exception('sms_trust seed failed')

    # Create output directory if it doesn't exist (legacy generated-files base)
    os.makedirs(app.config['OUTPUT_PATH'], exist_ok=True)
    # DOC thumbnail cache directory
    if app.config.get('DOC_THUMBNAIL_PATH'):
        os.makedirs(app.config['DOC_THUMBNAIL_PATH'], exist_ok=True)
    # Unified Storage tree (Shared / System / User)
    with app.app_context():
        from app import storage as _storage
        _storage.ensure_storage_tree()
    
    # Startup cleanup: mark any stale 'generating' files as failed
    with app.app_context():
        try:
            from app.models import GeneratedFile
            stale = GeneratedFile.query.filter(GeneratedFile.status.in_(['pending', 'generating'])).all()
            for gf in stale:
                gf.status = 'failed'
                gf.error_message = 'Server restarted during generation'
            if stale:
                db.session.commit()
        except Exception:
            db.session.rollback()  # Table may not exist yet (pre-migration)

    # Auto-create the system_settings + prompt_overrides tables if missing
    # so admins running an upgraded build don't have to re-run init_db.py
    # just for these. Other tables predate this feature and are already
    # present.
    with app.app_context():
        try:
            from app.models import (SystemSetting, PromptOverride,
                                    PromptVariant, PromptEndpointAssignment)
            SystemSetting.__table__.create(db.engine, checkfirst=True)
            PromptOverride.__table__.create(db.engine, checkfirst=True)
            PromptVariant.__table__.create(db.engine, checkfirst=True)
            PromptEndpointAssignment.__table__.create(db.engine, checkfirst=True)
        except Exception:
            pass  # broken DB connection / pre-init; settings will fall back to .env

    # Seed one built-in (active) prompt variant per registry key and migrate
    # any legacy prompt_overrides rows into the built-in variant's content.
    # Idempotent: existing built-in rows are never overwritten on boot.
    with app.app_context():
        try:
            from app import ai_prompts as _ai_prompts
            _ai_prompts.ensure_seeded()
        except Exception:
            pass  # pre-init DB; resolver falls back to bootstrap defaults

    # Auto-create the My Files sections + shares tables and patch
    # generated_files with the new columns. Same idempotent upgrade pattern
    # as the system_settings block above — missing prerequisites are
    # tolerated so a fresh deploy is still bootstrapped by init_db.py.
    with app.app_context():
        try:
            from app.models import FileSection, FileShare
            FileSection.__table__.create(db.engine, checkfirst=True)
            FileShare.__table__.create(db.engine, checkfirst=True)
        except Exception:
            pass

        # Add section_id / manual_position to generated_files if absent
        # (MariaDB / MySQL syntax — INFORMATION_SCHEMA lookup keeps this
        # idempotent and avoids needing Alembic for a single column add).
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                existing = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'generated_files'"
                ))}
                if 'section_id' not in existing:
                    conn.execute(text(
                        "ALTER TABLE generated_files ADD COLUMN section_id INT NULL, "
                        "ADD INDEX ix_generated_files_section_id (section_id), "
                        "ADD CONSTRAINT fk_generated_files_section "
                        "FOREIGN KEY (section_id) REFERENCES file_sections(id) ON DELETE SET NULL"
                    ))
                if 'manual_position' not in existing:
                    conn.execute(text(
                        "ALTER TABLE generated_files ADD COLUMN manual_position INT NOT NULL DEFAULT 0"
                    ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend; init_db.py will handle creation

        # Rename question_assets.language -> version and widen the enum to
        # include ENO / CHO. Same idempotent INFORMATION_SCHEMA pattern as
        # above so existing deployments upgrade without running
        # migrate_versions.py by hand. CHANGE COLUMN carries the unique index
        # over to the new column name automatically.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                row = conn.execute(text(
                    "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'question_assets' "
                    "AND COLUMN_NAME = 'language'"
                )).first()
                if row is not None:
                    conn.execute(text(
                        "ALTER TABLE question_assets CHANGE COLUMN language version "
                        "ENUM('EN','CH','BI','ENO','CHO') NOT NULL"
                    ))
                else:
                    vrow = conn.execute(text(
                        "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'question_assets' "
                        "AND COLUMN_NAME = 'version'"
                    )).first()
                    if vrow is not None and "'ENO'" not in (vrow[0] or '').upper():
                        conn.execute(text(
                            "ALTER TABLE question_assets MODIFY COLUMN version "
                            "ENUM('EN','CH','BI','ENO','CHO') NOT NULL"
                        ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend; migrate_versions.py covers it

        # AI Tools: create the llm_configs table and add the per-asset check
        # columns (check_state / check_result / check_raw / checked_at) if absent. Same
        # idempotent pattern so existing deployments upgrade automatically.
        try:
            from app.models import LLMConfig
            LLMConfig.__table__.create(db.engine, checkfirst=True)
        except Exception:
            pass

        # Parallel batch ops: add llm_configs.kind / max_concurrency if absent,
        # then back-fill a 'cloud' classification (with a sane concurrency) for
        # well-known hosted API hosts so existing endpoints light up parallel
        # mode automatically. Admins can override per-endpoint afterwards.
        try:
            from sqlalchemy import text
            _CLOUD_HOSTS = (
                'api.openai.com', 'openrouter.ai', 'api.poe.com',
                'generativelanguage.googleapis.com', 'api.anthropic.com',
                'api.groq.com', 'api.together.xyz', 'api.deepseek.com',
                'api.mistral.ai', 'api.x.ai',
            )
            with db.engine.begin() as conn:
                cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_configs'"
                ))}
                added = False
                if 'kind' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN kind VARCHAR(10) "
                        "NOT NULL DEFAULT 'local'"
                    ))
                    added = True
                if 'max_concurrency' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN max_concurrency INT "
                        "NOT NULL DEFAULT 1"
                    ))
                    added = True
                if 'service_tier' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN service_tier "
                        "VARCHAR(20) NOT NULL DEFAULT ''"
                    ))
                if 'service_tier_batch' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN service_tier_batch "
                        "VARCHAR(20) NOT NULL DEFAULT ''"
                    ))
                if 'api_protocol' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN api_protocol "
                        "VARCHAR(12) NOT NULL DEFAULT 'chat'"
                    ))
                if 'reasoning_effort' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN reasoning_effort "
                        "VARCHAR(10) NOT NULL DEFAULT ''"
                    ))
                if 'reasoning_summary' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN reasoning_summary "
                        "VARCHAR(10) NOT NULL DEFAULT ''"
                    ))
                if 'reasoning_max_tokens' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN reasoning_max_tokens "
                        "INT NULL"
                    ))
                if 'request_extra_json' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN request_extra_json "
                        "TEXT NULL"
                    ))
                if 'box_coord_order' not in cols:
                    conn.execute(text(
                        "ALTER TABLE llm_configs ADD COLUMN box_coord_order "
                        "VARCHAR(4) NOT NULL DEFAULT ''"
                    ))
                if added:
                    for row in conn.execute(text(
                        "SELECT id, base_url FROM llm_configs"
                    )):
                        base = (row[1] or '').lower()
                        if any(h in base for h in _CLOUD_HOSTS):
                            conn.execute(text(
                                "UPDATE llm_configs SET kind = 'cloud', "
                                "max_concurrency = 4 WHERE id = :id"
                            ), {'id': row[0]})
        except Exception:
            pass  # pre-init DB / non-MySQL backend; init_db.py will handle creation

        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                existing = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'question_assets'"
                ))}
                if 'check_state' not in existing:
                    conn.execute(text(
                        "ALTER TABLE question_assets ADD COLUMN check_state VARCHAR(20) NULL"
                    ))
                if 'check_result' not in existing:
                    conn.execute(text(
                        "ALTER TABLE question_assets ADD COLUMN check_result TEXT NULL"
                    ))
                if 'checked_at' not in existing:
                    conn.execute(text(
                        "ALTER TABLE question_assets ADD COLUMN checked_at DATETIME NULL"
                    ))
                if 'check_raw' not in existing:
                    conn.execute(text(
                        "ALTER TABLE question_assets ADD COLUMN check_raw TEXT NULL"
                    ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend; init_db.py will handle creation

        # Auto-tagging / verification: add the whole-question verified columns
        # (verified / verified_at / verified_by) if absent. Same idempotent
        # INFORMATION_SCHEMA pattern so existing deployments upgrade
        # automatically without a manual migration.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                existing = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'questions'"
                ))}
                if 'verified' not in existing:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN verified TINYINT(1) NOT NULL DEFAULT 0"
                    ))
                if 'verified_at' not in existing:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN verified_at DATETIME NULL"
                    ))
                if 'verified_by' not in existing:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN verified_by INT NULL"
                    ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend; init_db.py will handle creation

        # Question hierarchy (stem / parts) + per-subject PDF-import default.
        # Additive nullable columns; existing rows stay standalone roots.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                q_cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'questions'"
                ))}
                if 'parent_id' not in q_cols:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN parent_id INT NULL"
                    ))
                if 'part' not in q_cols:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN part VARCHAR(10) NULL"
                    ))
                if 'part_sort' not in q_cols:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN part_sort INT NULL"
                    ))
                if 'qno_end' not in q_cols:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN qno_end INT NULL"
                    ))
                if 'needs_prev_parts' not in q_cols:
                    conn.execute(text(
                        "ALTER TABLE questions "
                        "ADD COLUMN needs_prev_parts TINYINT(1) NOT NULL DEFAULT 0"
                    ))
                if 'block_end' not in q_cols:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN block_end VARCHAR(10) NULL"
                    ))
                idx_names = {row[0] for row in conn.execute(text(
                    "SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'questions'"
                ))}
                if 'ix_questions_parent_id' not in idx_names:
                    conn.execute(text(
                        "ALTER TABLE questions ADD INDEX ix_questions_parent_id (parent_id)"
                    ))
                fk_names = {row[0] for row in conn.execute(text(
                    "SELECT CONSTRAINT_NAME FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'questions' "
                    "AND CONSTRAINT_TYPE = 'FOREIGN KEY'"
                ))}
                if 'fk_questions_parent' not in fk_names:
                    conn.execute(text(
                        "ALTER TABLE questions "
                        "ADD CONSTRAINT fk_questions_parent "
                        "FOREIGN KEY (parent_id) REFERENCES questions(id) ON DELETE RESTRICT"
                    ))
                s_cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subjects'"
                ))}
                if 'split_parts_default' not in s_cols:
                    conn.execute(text(
                        "ALTER TABLE subjects "
                        "ADD COLUMN split_parts_default TINYINT(1) NOT NULL DEFAULT 0"
                    ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend; init_db.py will handle creation

        # Marks: per-leaf allocation (whole-question total is derived) and
        # per-subject "spacing by marks" rules (JSON). Additive, nullable.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                q_cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'questions'"
                ))}
                if q_cols and 'marks' not in q_cols:
                    conn.execute(text(
                        "ALTER TABLE questions ADD COLUMN marks SMALLINT NULL"
                    ))
                s_cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subjects'"
                ))}
                if s_cols and 'marks_spacing' not in s_cols:
                    conn.execute(text(
                        "ALTER TABLE subjects ADD COLUMN marks_spacing TEXT NULL"
                    ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend

        # WHOLE = unsplit original on a root (Combine restore). Widen the
        # asset_type enum; existing QUE/ANS/SOL rows are unchanged.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                row = conn.execute(text(
                    "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'question_assets' "
                    "AND COLUMN_NAME = 'asset_type'"
                )).first()
                if row is not None and "'WHOLE'" not in (row[0] or '').upper():
                    conn.execute(text(
                        "ALTER TABLE question_assets MODIFY COLUMN asset_type "
                        "ENUM('QUE','ANS','SOL','WHOLE') NOT NULL"
                    ))
        except Exception:
            pass

        # Subject AI tuning: per-subject prompt notes + tag-correction log
        # tables, and an optional `description` hint column on every
        # taxonomy table (rendered into the auto-tag taxonomy block).
        try:
            from app.models import SubjectPromptNote, TagCorrection
            SubjectPromptNote.__table__.create(db.engine, checkfirst=True)
            TagCorrection.__table__.create(db.engine, checkfirst=True)
        except Exception:
            pass
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                for _tbl in ('topics', 'subtopics', 'chapters', 'subchapters'):
                    cols = {row[0] for row in conn.execute(text(
                        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
                    ), {'t': _tbl})}
                    if cols and 'description' not in cols:
                        conn.execute(text(
                            f"ALTER TABLE {_tbl} ADD COLUMN description VARCHAR(300) NULL"
                        ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend

        # Optional Traditional Chinese names (ADR-017). `name` stays the
        # English one; nothing is backfilled.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                for _tbl, _len in (('subjects', 100), ('topics', 200), ('subtopics', 200),
                                   ('chapters', 200), ('subchapters', 200)):
                    cols = {row[0] for row in conn.execute(text(
                        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
                    ), {'t': _tbl})}
                    if cols and 'name_zh' not in cols:
                        conn.execute(text(
                            f"ALTER TABLE {_tbl} ADD COLUMN name_zh VARCHAR({_len}) NULL"
                        ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend

        # Hidden topics / chapters (subtopics / subchapters already have it).
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                for _tbl in ('topics', 'chapters'):
                    cols = {row[0] for row in conn.execute(text(
                        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
                    ), {'t': _tbl})}
                    if cols and 'hidden' not in cols:
                        conn.execute(text(
                            f"ALTER TABLE {_tbl} ADD COLUMN hidden TINYINT(1) NOT NULL DEFAULT 0"
                        ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend

        # Dashboard filter number prefixes ("01 Basic Algebra"). Topic on,
        # subtopic off, for every existing subject.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'subjects'"
                ))}
                if cols and 'topic_number_prefix' not in cols:
                    conn.execute(text(
                        "ALTER TABLE subjects ADD COLUMN topic_number_prefix "
                        "TINYINT(1) NOT NULL DEFAULT 1"
                    ))
                if cols and 'subtopic_number_prefix' not in cols:
                    conn.execute(text(
                        "ALTER TABLE subjects ADD COLUMN subtopic_number_prefix "
                        "TINYINT(1) NOT NULL DEFAULT 0"
                    ))
                # Dashboard / Present preview format order ("MD,IMG,DOC");
                # NULL = built-in IMG, MD, DOC.
                if cols and 'preview_format_priority' not in cols:
                    conn.execute(text(
                        "ALTER TABLE subjects ADD COLUMN preview_format_priority "
                        "VARCHAR(20) NULL"
                    ))
        except Exception:
            pass  # pre-init DB / non-MySQL backend

        # Subject restore points (docs/modules/subject-snapshots.md): the
        # table, then one `baseline` point for every subject that has none
        # yet (first boot with the feature, or a subject added since).
        try:
            from app.models import SubjectRestorePoint
            SubjectRestorePoint.__table__.create(db.engine, checkfirst=True)
        except Exception:
            pass
        # `pinned` is not created by checkfirst on a table that already
        # exists. A pinned point is kept by prune until an admin unpins it.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_NAME = 'subject_restore_points'"
                ))}
                if cols and 'pinned' not in cols:
                    conn.execute(text(
                        "ALTER TABLE subject_restore_points "
                        "ADD COLUMN pinned TINYINT(1) NOT NULL DEFAULT 0"
                    ))
        except Exception:
            pass
        try:
            from app import subject_snapshot
            subject_snapshot.ensure_baselines()
        except Exception:
            db.session.rollback()

        # Last folder each user had open in the file browser / file selector.
        # One JSON blob, keyed by scope (`user` vs super-admin `admin`).
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                cols = {row[0] for row in conn.execute(text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users'"
                ))}
                if cols and 'file_browser_location' not in cols:
                    conn.execute(text(
                        "ALTER TABLE users ADD COLUMN file_browser_location TEXT NULL"
                    ))
        except Exception:
            pass

        # question_assets.file_path is a forward-slash path relative to
        # SOURCE_PATH. Older MATC DSE imports stored Windows backslashes.
        # /dashboard/files/ looks the path up after turning `\` into `/`,
        # so those Answer / Solution previews 404 even though the file is
        # on disk. CHAR(92) is the backslash; a second boot updates 0 rows.
        try:
            from sqlalchemy import text
            with db.engine.begin() as conn:
                result = conn.execute(text(
                    "UPDATE question_assets "
                    "SET file_path = REPLACE(file_path, CHAR(92), '/') "
                    "WHERE LOCATE(CHAR(92), file_path) > 0"
                ))
                if result.rowcount:
                    app.logger.info(
                        'normalised %s question_assets.file_path row(s) '
                        'to forward slashes',
                        result.rowcount,
                    )
        except Exception:
            app.logger.exception(
                'question_assets file_path slash normalisation failed')

        # User groups (docs/modules/user-groups.md). Members inherit the
        # highest per-subject role; effective access still goes through
        # authz.compute_levels. checkfirst is a no-op once the tables exist.
        # Parent table first: the other two reference user_groups.id.
        try:
            from app.models import UserGroup, UserGroupMember, UserGroupPermission
            UserGroup.__table__.create(db.engine, checkfirst=True)
            UserGroupPermission.__table__.create(db.engine, checkfirst=True)
            UserGroupMember.__table__.create(db.engine, checkfirst=True)
        except Exception:
            app.logger.exception('user group tables were not created')

        # Agent endpoint, Review and Requests (docs/modules/agent-mcp.md,
        # review.md, requests.md): new tables only, parents first (the review
        # items / request rows point at review_batches / support_requests).
        # checkfirst is a no-op once they exist.
        from app.models import AGENT_REVIEW_REQUEST_MODELS
        for _model in AGENT_REVIEW_REQUEST_MODELS:
            try:
                _model.__table__.create(db.engine, checkfirst=True)
            except Exception:
                app.logger.exception('table %s was not created', _model.__tablename__)

        # Chat links (docs/modules/chat-links.md, standalone): new tables
        # only, parents first. checkfirst is a no-op once they exist.
        from app.models import CHAT_LINK_MODELS
        for _model in CHAT_LINK_MODELS:
            try:
                _model.__table__.create(db.engine, checkfirst=True)
            except Exception:
                app.logger.exception('table %s was not created', _model.__tablename__)

    # Load DB-backed system settings into app.config, overriding the
    # .env / Config bootstrap. Safe to call before init_db.py — missing
    # tables are swallowed and the bootstrap defaults remain authoritative.
    from app import settings as _system_settings
    _system_settings.load_all(app)

    return app

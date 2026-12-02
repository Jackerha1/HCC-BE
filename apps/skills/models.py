"""Skills of a workspace [Hợp đồng: schema of Dify 1.20.0].

A skill is a folder whose `SKILL.md` front matter names and describes it. The draft is a tree of files (text kept in
the row, other files as tool files); publishing packs the tree into a zip (a tool file) with a manifest, numbered per
skill. Agents bind skills (`agent_skill_bindings`); tags use the workspace tag tables (type `skill`).
"""

from django.db import models

from core.dbfields import index, stamp, unique, varchar
from core.ids import uuid7


class Skill(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    tenant_id = models.UUIDField()
    name = varchar(64)
    display_name = varchar(128)
    icon = varchar(16, default="📄")
    description = varchar(1024, default="")
    name_manually_edited = models.BooleanField(default=False, db_default=False)
    visibility = varchar(32, default="workspace")
    latest_published_version_id = models.UUIDField(null=True)
    created_by = models.UUIDField(null=True)
    updated_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "skills"
        constraints = [unique("skill_tenant_name_unique", "tenant_id", "name")]
        indexes = [index("skills_tenant_updated_at_idx", "tenant_id", "updated_at")]


class SkillDraftFile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    skill_id = models.UUIDField()
    path = varchar(512)
    kind = varchar(32)
    storage = varchar(32, null=True)
    mime_type = varchar(255, null=True)
    content_text = models.TextField(null=True)
    tool_file_id = models.UUIDField(null=True)
    size = models.BigIntegerField(null=True)
    hash = varchar(255, null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "skill_draft_files"
        constraints = [unique("skill_draft_file_skill_path_unique", "skill_id", "path")]
        indexes = [index("skill_draft_files_skill_path_idx", "skill_id", "path")]


class SkillVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7)
    skill_id = models.UUIDField()
    version_number = models.IntegerField()
    version_name = varchar(128, default="")
    publish_note = varchar(1024, default="")
    manifest = models.TextField()
    archive_tool_file_id = models.UUIDField()
    hash_code = varchar(255)
    archive_size = models.BigIntegerField()
    published_by = models.UUIDField(null=True)
    created_at = stamp(6)
    updated_at = stamp(6)

    class Meta:
        db_table = "skill_versions"
        constraints = [unique("skill_version_skill_number_unique", "skill_id", "version_number")]
        indexes = [index("skill_versions_skill_created_at_idx", "skill_id", "created_at")]

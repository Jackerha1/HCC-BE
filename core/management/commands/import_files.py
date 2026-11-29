"""Copy stored files from a directory (for example Dify's storage volume) into this backend's
storage, keeping each file's path relative to the directory as its key (upload_files/<tenant>/...)."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core import storage


class Command(BaseCommand):
    help = "Copy files under DIRECTORY into the configured storage (keys = relative paths)."

    def add_arguments(self, parser):
        parser.add_argument("directory")
        parser.add_argument("--prefix", default="upload_files", help="only copy keys under this prefix")

    def handle(self, *args, directory, prefix, **options):
        root = Path(directory)
        if not root.is_dir():
            raise CommandError(f"{root} is not a directory")
        copied = skipped = 0
        for path in sorted((root / prefix).rglob("*")):
            if not path.is_file():
                continue
            key = path.relative_to(root).as_posix()
            if storage.exists(key):
                skipped += 1
                continue
            storage.save(key, path.read_bytes())
            copied += 1
        self.stdout.write(f"copied {copied} files, {skipped} already present")

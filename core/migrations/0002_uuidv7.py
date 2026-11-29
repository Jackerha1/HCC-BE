"""uuidv7(): the column default of the credential tables (time-ordered RFC 9562 version 7 ids).

The first 48 bits of a random uuid are replaced with the current Unix time in milliseconds and the
version nibble is set to 7 (bits 52 and 53; the random uuid already carries version bits 0100).
"""

from django.db import migrations

CREATE = """
CREATE OR REPLACE FUNCTION public.uuidv7() RETURNS uuid
    LANGUAGE sql PARALLEL SAFE
    AS $$
        SELECT encode(
            set_bit(set_bit(
                overlay(uuid_send(gen_random_uuid())
                        placing substring(int8send((extract(epoch FROM clock_timestamp()) * 1000)::bigint) FROM 3)
                        FROM 1 FOR 6),
                52, 1), 53, 1),
            'hex')::uuid;
    $$;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0001_extensions")]
    operations = [migrations.RunSQL(CREATE, reverse_sql="DROP FUNCTION IF EXISTS public.uuidv7();")]

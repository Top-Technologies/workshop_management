# -*- coding: utf-8 -*-


def migrate(cr, version):
    cr.execute(
        """
        SELECT 1
          FROM information_schema.tables
         WHERE table_schema = current_schema()
           AND table_name = 'workshop_spare_request'
        """
    )
    if not cr.fetchone():
        return
    cr.execute(
        """
        SELECT 1
          FROM information_schema.columns
         WHERE table_schema = current_schema()
           AND table_name = 'workshop_spare_request'
           AND column_name = 'request_type'
        """
    )
    if not cr.fetchone():
        cr.execute(
            "ALTER TABLE workshop_spare_request ADD COLUMN request_type varchar"
        )
    cr.execute(
        """
        UPDATE workshop_spare_request
           SET request_type = 'spare'
         WHERE request_type IS NULL
        """
    )

# -*- coding: utf-8 -*-


def _column_exists(cr, table, column):
    cr.execute(
        """
        SELECT 1
          FROM information_schema.columns
         WHERE table_schema = current_schema()
           AND table_name = %s
           AND column_name = %s
        """,
        [table, column],
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    if not _column_exists(cr, "sale_order", "workshop_sale_channel"):
        cr.execute("ALTER TABLE sale_order ADD COLUMN workshop_sale_channel varchar")
    cr.execute(
        """
        UPDATE sale_order
           SET workshop_sale_channel = 'workshop'
         WHERE workshop_sale_channel IS NULL
           AND workshop_request_id IS NOT NULL
        """
    )
    cr.execute(
        """
        UPDATE sale_order
           SET workshop_sale_channel = 'direct'
         WHERE workshop_sale_channel IS NULL
        """
    )
    if _column_exists(cr, "workshop_job_order", "workshop_client_class"):
        cr.execute(
            """
            UPDATE workshop_job_order
               SET workshop_client_class = 'standard'
             WHERE workshop_client_class IS NULL
            """
        )

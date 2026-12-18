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
    table = "workshop_spare_request_line"
    if not _column_exists(cr, table, "qty_approved"):
        cr.execute(
            "ALTER TABLE workshop_spare_request_line "
            "ADD COLUMN qty_approved double precision DEFAULT 0"
        )
    if not _column_exists(cr, table, "qty_used"):
        cr.execute(
            "ALTER TABLE workshop_spare_request_line "
            "ADD COLUMN qty_used double precision DEFAULT 0"
        )
    if not _column_exists(cr, table, "qty_pool_remaining"):
        cr.execute(
            "ALTER TABLE workshop_spare_request_line "
            "ADD COLUMN qty_pool_remaining double precision DEFAULT 0"
        )
    cr.execute(
        """
        UPDATE workshop_spare_request_line line
           SET qty_approved = line.qty_requested,
               qty_pool_remaining = line.qty_requested
          FROM workshop_spare_request request
         WHERE request.id = line.spare_request_id
           AND request.request_type = 'consumable'
           AND request.state IN ('store_approved', 'issued')
           AND COALESCE(line.qty_approved, 0) = 0
        """
    )

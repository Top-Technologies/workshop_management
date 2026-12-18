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
    """Baseline existing spare invoice lines so only later edits raise a warning."""
    required = (
        ("account_move_line", "workshop_spare_line_id"),
        ("account_move_line", "workshop_origin_qty"),
        ("account_move_line", "workshop_origin_price"),
        ("sale_order_line", "workshop_spare_line_id"),
    )
    if not all(_column_exists(cr, table, column) for table, column in required):
        return
    cr.execute(
        """
        UPDATE account_move_line aml
           SET workshop_spare_line_id = src.workshop_spare_line_id,
               workshop_origin_qty = aml.quantity,
               workshop_origin_price = aml.price_unit
          FROM (
                SELECT DISTINCT ON (rel.invoice_line_id)
                       rel.invoice_line_id,
                       sol.workshop_spare_line_id
                  FROM sale_order_line_invoice_rel rel
                  JOIN sale_order_line sol ON sol.id = rel.order_line_id
                 WHERE sol.workshop_spare_line_id IS NOT NULL
                 ORDER BY rel.invoice_line_id, sol.id
               ) src
         WHERE aml.id = src.invoice_line_id
           AND aml.workshop_spare_line_id IS NULL
        """
    )

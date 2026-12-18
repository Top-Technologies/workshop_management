# -*- coding: utf-8 -*-


def _table_exists(cr, table):
    cr.execute(
        """
        SELECT 1
          FROM information_schema.tables
         WHERE table_schema = current_schema()
           AND table_name = %s
        """,
        [table],
    )
    return bool(cr.fetchone())


def _add_column(cr, table, column, definition):
    if not _table_exists(cr, table):
        return False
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
    if not cr.fetchone():
        cr.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, definition))
    return True


def migrate(cr, version):
    # These models may be new on this database. The ORM creates the table
    # and columns after pre-migrate; there is nothing to backfill yet.
    if _add_column(cr, "workshop_equipment_type", "is_vehicle", "boolean"):
        cr.execute(
            """
            UPDATE workshop_equipment_type t
               SET is_vehicle = TRUE
              FROM ir_model_data d
             WHERE d.module = 'workshop_management'
               AND d.name = 'equipment_type_vehicle'
               AND d.model = 'workshop.equipment.type'
               AND d.res_id = t.id
               AND (t.is_vehicle IS NULL OR t.is_vehicle IS FALSE)
            """
        )
    if _add_column(cr, "workshop_work_type", "is_punch", "boolean"):
        cr.execute(
            """
            UPDATE workshop_work_type t
               SET is_punch = TRUE
              FROM ir_model_data d
             WHERE d.module = 'workshop_management'
               AND d.name = 'work_type_overhaul'
               AND d.model = 'workshop.work.type'
               AND d.res_id = t.id
               AND (t.is_punch IS NULL OR t.is_punch IS FALSE)
            """
        )
    _add_column(cr, "workshop_task_master", "is_punch", "boolean")

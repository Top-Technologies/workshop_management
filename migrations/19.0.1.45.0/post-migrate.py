# -*- coding: utf-8 -*-


def migrate(cr, version):
    """Fill job service type from the equipment when the job has none yet."""
    cr.execute(
        """
        UPDATE workshop_job_order AS job
           SET work_type_id = equipment.work_type
          FROM workshop_request AS request
          JOIN workshop_equipment AS equipment
            ON equipment.id = request.equipment_id
         WHERE job.request_id = request.id
           AND job.work_type_id IS NULL
           AND equipment.work_type IS NOT NULL
        """
    )

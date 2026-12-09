
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, OperationalError
from django.utils import timezone

import time

from app.models import (
    School,
    SyncTracker,
    AcademicYear,
    Class,
    Division,
    Teacher,
    SubjectMaster,
    Subject,
    Student,
    Parent,
    TeacherProfile,
    TeacherPeriodAllocation,
    TeacherRemark,
    Timetable,
    Homework,
    HomeworkComment,
)


class Command(BaseCommand):

    help = "Migrate teacher dashboard and homework data from MySQL to PostgreSQL"

    BATCH_SIZE = 1000
    SOURCE_DB = "mysql"

    # =====================================================
    # COMMAND ARGUMENTS
    # =====================================================

    def add_arguments(self, parser):

        parser.add_argument(
            "--school-short-name",
            type=str,
            required=False,
            help="Short name of the school to migrate"
        )

    # =====================================================
    # COMMON LOGGING
    # =====================================================

    def log_sync(
        self,
        school,
        source_table,
        source_primary_id,
        target_table,
        target_primary_id,
        action,
        status,
        error_message=""
    ):

        SyncTracker.objects.create(
            school=school,
            source_table=source_table,
            source_primary_id=str(source_primary_id),
            target_table=target_table,
            target_primary_id=target_primary_id,
            sync_action=action,
            sync_status=status,
            synced_at=timezone.now(),
            error_message=error_message
        )

    # =====================================================
    # MYSQL CHUNK FETCH
    # =====================================================

    def fetch_in_chunks(self, query, retries=3):

        for attempt in range(retries):

            try:

                connection = connections[self.SOURCE_DB]

                connection.close_if_unusable_or_obsolete()

                with connection.cursor() as cursor:

                    cursor.execute(query)

                    columns = [
                        column[0]
                        for column in cursor.description
                    ]

                    while True:

                        rows = cursor.fetchmany(self.BATCH_SIZE)

                        if not rows:
                            break

                        yield [
                            dict(zip(columns, row))
                            for row in rows
                        ]

                return

            except OperationalError as error:

                if "2013" in str(error) and attempt < retries - 1:

                    self.stdout.write(
                        self.style.WARNING(
                            f"MySQL connection lost. "
                            f"Retrying {attempt + 1}/{retries - 1}"
                        )
                    )

                    connections[self.SOURCE_DB].close()

                    time.sleep(2)

                    continue

                raise

    # =====================================================
    # SCHOOL IDENTIFICATION
    # =====================================================


    def get_school(self, requested_short_name=None):

        # Step 1: Get school details from settings.
        query = """
            SELECT
                institute_name,
                short_name
            FROM settings
            LIMIT 1
        """

        source_settings = []

        for chunk in self.fetch_in_chunks(query):
            source_settings.extend(chunk)

        if not source_settings:
            raise CommandError(
                "School details not found in MySQL settings table."
            )

        source_institute_name = (
            source_settings[0]["institute_name"] or ""
        ).strip()

        source_short_name = (
            source_settings[0]["short_name"] or ""
        ).strip()

        # Step 2: If settings.short_name is blank,
        # retrieve it from school_settings.
        if not source_short_name:

            self.stdout.write(
                self.style.WARNING(
                    "short_name is empty in settings. "
                    "Checking school_settings table..."
                )
            )

            school_settings_query = """
                SELECT short_name
                FROM school_settings
                WHERE short_name IS NOT NULL
                AND TRIM(short_name) != ''
                LIMIT 1
            """

            for chunk in self.fetch_in_chunks(school_settings_query):
                if chunk:
                    source_short_name = (
                        chunk[0]["short_name"] or ""
                    ).strip()
                    break

        # Step 3: Ensure short_name was found.
        if not source_short_name:
            raise CommandError(
                "School short_name is empty in both "
                "settings and school_settings tables."
            )

        # Step 4: Validate requested short name if provided.
        if requested_short_name:
            if requested_short_name.strip() != source_short_name:
                raise CommandError(
                    f"Source database belongs to "
                    f"'{source_short_name}', not "
                    f"'{requested_short_name}'."
                )

        # Step 5: Find the existing school in PostgreSQL.
        school_obj = School.objects.filter(
            short_name=source_short_name
        ).first()

        if not school_obj:
            raise CommandError(
                f"School with short_name '{source_short_name}' "
                f"does not exist in PostgreSQL. "
                f"Run the existing school ETL first."
            )

        # Step 6: Display identified school.
        self.stdout.write(
            self.style.SUCCESS(
                f"School identified: {school_obj.name} "
                f"| Short Name: {source_short_name} "
                f"| School ID: {school_obj.id}"
            )
        )

        return school_obj


    # =====================================================
    # LOAD EXISTING POSTGRESQL MAPPINGS
    # =====================================================

    def load_mappings(self, school_obj):

        self.school = school_obj

        self.academic_year_map = {
            str(obj.name): obj
            for obj in AcademicYear.objects.filter(
                school=school_obj
            )
        }

        self.teacher_map = {
            obj.teacher_id: obj
            for obj in Teacher.objects.filter(
                school=school_obj
            )
            if obj.teacher_id is not None
        }

        self.class_map = {
            obj.source_class_id: obj
            for obj in Class.objects.filter(
                school=school_obj
            )
            if obj.source_class_id is not None
        }

        self.division_map = {
            obj.source_section_id: obj
            for obj in Division.objects.filter(
                school=school_obj
            )
            if obj.source_section_id is not None
        }

        self.subject_master_map = {
            obj.source_sm_id: obj
            for obj in SubjectMaster.objects.filter(
                school=school_obj
            )
            if obj.source_sm_id is not None
        }

        self.student_map = {
            str(obj.unique_user_id): obj
            for obj in Student.objects.filter(
                school=school_obj
            )
            if obj.unique_user_id is not None
        }

        self.parent_map = {
            str(obj.unique_user_id): obj
            for obj in Parent.objects.filter(
                school=school_obj
            )
            if obj.unique_user_id is not None
        }

        # Full source identity for subject allocation.
        self.subject_map = {}

        subjects = Subject.objects.filter(
            school=school_obj
        ).select_related(
            "teacher",
            "class_ref",
            "division",
            "subject_master",
            "academic_year"
        )

        for obj in subjects:

            if not all([
                obj.teacher,
                obj.class_ref,
                obj.division,
                obj.subject_master,
                obj.academic_year
            ]):
                continue

            key = (
                obj.subject_master.source_sm_id,
                obj.class_ref.source_class_id,
                obj.division.source_section_id,
                obj.teacher.teacher_id,
                str(obj.academic_year.name)
            )

            self.subject_map[key] = obj

        self.stdout.write(
            self.style.SUCCESS(
                "Existing school, teacher, student, parent, "
                "class, division, subject and academic-year "
                "mappings loaded."
            )
        )

    # =====================================================
    # COMMON FAILURE LOGGER
    # =====================================================

    def log_failure(
        self,
        school,
        source_table,
        source_id,
        target_table,
        error
    ):

        self.log_sync(
            school=school,
            source_table=source_table,
            source_primary_id=source_id,
            target_table=target_table,
            target_primary_id=0,
            action="UPSERT",
            status="FAILED",
            error_message=str(error)
        )

        self.stdout.write(
            self.style.ERROR(
                f"{source_table} | Source ID {source_id} | {error}"
            )
        )

    # =====================================================
    # CHECK WHETHER PILLAR DATA ALREADY EXISTS
    # =====================================================

    def should_run_pillar(self, model, school, pillar_name):

        if model.objects.filter(school=school).exists():

            self.stdout.write(
                self.style.WARNING(
                    f"{pillar_name}: Data already exists. Skipping ETL."
                )
            )

            return False

        self.stdout.write(
            self.style.SUCCESS(
                f"{pillar_name}: No existing data found. Starting ETL..."
            )
        )

        return True

    # =====================================================
    # 1. TEACHER PROFILE
    # Source: teacher
    # =====================================================

    def sync_teacher_profiles(self, school):

        if not self.should_run_pillar(
            TeacherProfile, school, "Teacher Profile"
        ):
            return

        self.stdout.write(
            self.style.WARNING("1. Syncing teacher profiles...")
        )

        query = """
            SELECT
                teacher_id,
                father_spouse_name,
                religion,
                phone,
                tc_id
            FROM teacher
        """

        for chunk in self.fetch_in_chunks(query):

            for row in chunk:

                source_id = row["teacher_id"]

                try:

                    teacher_obj = self.teacher_map.get(source_id)

                    if not teacher_obj:

                        raise ValueError(
                            f"Teacher {source_id} not found "
                            f"in PostgreSQL."
                        )

                    profile_obj, created = (
                        TeacherProfile.objects.update_or_create(

                            school=school,
                            source_teacher_id=source_id,

                            defaults={
                                "teacher": teacher_obj,
                                "father_spouse_name": row["father_spouse_name"],
                                "religion": row["religion"],
                                "phone": row["phone"],
                                "tc_id": row["tc_id"],
                            }
                        )
                    )

                    self.log_sync(
                        school,
                        "teacher",
                        source_id,
                        "teacher_profile",
                        profile_obj.id,
                        "INSERT" if created else "UPDATE",
                        "SUCCESS"
                    )

                except Exception as error:

                    self.log_failure(
                        school,
                        "teacher",
                        source_id,
                        "teacher_profile",
                        error
                    )

        self.stdout.write(
            self.style.SUCCESS("Teacher profile sync completed.")
        )

    # =====================================================
    # 2. TEACHER PERIOD ALLOCATION
    # Source: teachers_period_allocation
    # =====================================================

    def sync_teacher_period_allocation(self, school):


        if not self.should_run_pillar(
            TeacherPeriodAllocation, school, "Teacher Period Allocation"
        ):
            return

        self.stdout.write(
            self.style.WARNING(
                "2. Syncing teacher period allocations..."
            )
        )

        query = """
            SELECT
                t_p_id,
                teacher_id,
                periods_allocated,
                periods_used,
                academic_yr
            FROM teachers_period_allocation
        """

        for chunk in self.fetch_in_chunks(query):

            for row in chunk:

                source_id = row["t_p_id"]

                try:

                    teacher_obj = self.teacher_map.get(
                        row["teacher_id"]
                    )

                    year_name = str(row["academic_yr"] or "")

                    academic_year_obj = self.academic_year_map.get(
                        year_name
                    )

                    if not teacher_obj:

                        raise ValueError(
                            f"Teacher {row['teacher_id']} not found."
                        )

                    if not academic_year_obj:

                        raise ValueError(
                            f"Academic year {year_name} not found."
                        )

                    allocation_obj, created = (
                        TeacherPeriodAllocation.objects.update_or_create(

                            school=school,
                            source_period_allocation_id=source_id,

                            defaults={
                                "teacher": teacher_obj,
                                "academic_year": academic_year_obj,
                                "periods_allocated": (
                                    row["periods_allocated"] or 0
                                ),
                                "periods_used": (
                                    row["periods_used"] or 0
                                ),
                            }
                        )
                    )

                    self.log_sync(
                        school,
                        "teachers_period_allocation",
                        source_id,
                        "teachers_period_allocation",
                        allocation_obj.id,
                        "INSERT" if created else "UPDATE",
                        "SUCCESS"
                    )

                except Exception as error:

                    self.log_failure(
                        school,
                        "teachers_period_allocation",
                        source_id,
                        "teachers_period_allocation",
                        error
                    )

        self.stdout.write(
            self.style.SUCCESS(
                "Teacher period allocation sync completed."
            )
        )

    # =====================================================
    # 3. TEACHER REMARKS
    # Source: teachers_remark
    # =====================================================

    def sync_teacher_remarks(self, school):

        if not self.should_run_pillar(
            TeacherRemark, school, "Teacher Remarks"
        ):
            return

        self.stdout.write(
            self.style.WARNING("3. Syncing teacher remarks...")
        )

        query = """
            SELECT
                t_remark_id,
                teachers_id,
                remark_subject,
                remark_desc,
                remark_type,
                remark_date,
                publish_date,
                dataentry_by,
                publish,
                acknowledge,
                academic_yr
            FROM teachers_remark
        """

        for chunk in self.fetch_in_chunks(query):

            for row in chunk:

                source_id = row["t_remark_id"]

                try:

                    teacher_obj = self.teacher_map.get(
                        row["teachers_id"]
                    )

                    data_entry_teacher_obj = self.teacher_map.get(
                        row["dataentry_by"]
                    )

                    year_name = str(row["academic_yr"] or "")

                    academic_year_obj = self.academic_year_map.get(
                        year_name
                    )

                    if not teacher_obj:

                        raise ValueError(
                            f"Remark recipient teacher "
                            f"{row['teachers_id']} not found."
                        )

                    if not academic_year_obj:

                        raise ValueError(
                            f"Academic year {year_name} not found."
                        )

                    remark_obj, created = (
                        TeacherRemark.objects.update_or_create(

                            school=school,
                            source_remark_id=source_id,

                            defaults={
                                "teacher": teacher_obj,
                                "data_entry_by": data_entry_teacher_obj,
                                "academic_year": academic_year_obj,
                                "remark_subject": row["remark_subject"],
                                "remark_desc": row["remark_desc"],
                                "remark_type": row["remark_type"],
                                "remark_date": row["remark_date"],
                                "publish_date": row["publish_date"],
                                "publish": row["publish"],
                                "acknowledge": row["acknowledge"],
                            }
                        )
                    )

                    self.log_sync(
                        school,
                        "teachers_remark",
                        source_id,
                        "teachers_remark",
                        remark_obj.id,
                        "INSERT" if created else "UPDATE",
                        "SUCCESS"
                    )

                except Exception as error:

                    self.log_failure(
                        school,
                        "teachers_remark",
                        source_id,
                        "teachers_remark",
                        error
                    )

        self.stdout.write(
            self.style.SUCCESS("Teacher remarks sync completed.")
        )

    # =====================================================
    # 4. TIMETABLE
    # Source: timetable
    # =====================================================

    def sync_timetable(self, school):

        if not self.should_run_pillar(
            Timetable, school, "Timetable"
        ):
            return

        self.stdout.write(
            self.style.WARNING("4. Syncing timetable...")
        )

        query = """
            SELECT
                t_id,
                `date`,
                class_id,
                section_id,
                time_in,
                time_out,
                period_no,
                monday,
                tuesday,
                wednesday,
                thursday,
                friday,
                sat_in,
                sat_out,
                saturday,
                status,
                academic_yr
            FROM timetable
        """

        for chunk in self.fetch_in_chunks(query):

            for row in chunk:

                source_id = row["t_id"]

                try:

                    class_obj = self.class_map.get(
                        row["class_id"]
                    )

                    division_obj = self.division_map.get(
                        row["section_id"]
                    )

                    year_name = str(row["academic_yr"] or "")

                    academic_year_obj = self.academic_year_map.get(
                        year_name
                    )

                    if not class_obj:

                        raise ValueError(
                            f"Class {row['class_id']} not found."
                        )

                    if not division_obj:

                        raise ValueError(
                            f"Division {row['section_id']} not found."
                        )

                    if not academic_year_obj:

                        raise ValueError(
                            f"Academic year {year_name} not found."
                        )

                    timetable_obj, created = (
                        Timetable.objects.update_or_create(

                            school=school,
                            source_timetable_id=source_id,

                            defaults={
                                "class_ref": class_obj,
                                "division": division_obj,
                                "academic_year": academic_year_obj,
                                "timetable_date": row["date"],
                                "time_in": row["time_in"],
                                "time_out": row["time_out"],
                                "period_no": row["period_no"],
                                "monday": row["monday"],
                                "tuesday": row["tuesday"],
                                "wednesday": row["wednesday"],
                                "thursday": row["thursday"],
                                "friday": row["friday"],
                                "sat_in": row["sat_in"],
                                "sat_out": row["sat_out"],
                                "saturday": row["saturday"],
                                "status": row["status"],
                            }
                        )
                    )

                    self.log_sync(
                        school,
                        "timetable",
                        source_id,
                        "timetable",
                        timetable_obj.id,
                        "INSERT" if created else "UPDATE",
                        "SUCCESS"
                    )

                except Exception as error:

                    self.log_failure(
                        school,
                        "timetable",
                        source_id,
                        "timetable",
                        error
                    )

        self.stdout.write(
            self.style.SUCCESS("Timetable sync completed.")
        )

    # =====================================================
    # 5. HOMEWORK
    # Source: homework
    # Uses existing Homework model
    # =====================================================

    def sync_homework(self, school):

        if not self.should_run_pillar(
            Homework, school, "Homework"
        ):
            return

        self.stdout.write(
            self.style.WARNING("5. Syncing homework...")
        )

        query = """
            SELECT
                homework_id,
                description,
                teacher_id,
                section_id,
                sm_id,
                class_id,
                end_date,
                start_date,
                publish_date,
                academic_yr,
                publish
            FROM homework
        """

        for chunk in self.fetch_in_chunks(query):

            for row in chunk:

                source_id = row["homework_id"]

                try:

                    teacher_obj = self.teacher_map.get(
                        row["teacher_id"]
                    )

                    class_obj = self.class_map.get(
                        row["class_id"]
                    )

                    division_obj = self.division_map.get(
                        row["section_id"]
                    )

                    subject_master_obj = self.subject_master_map.get(
                        row["sm_id"]
                    )

                    year_name = str(row["academic_yr"] or "")

                    academic_year_obj = self.academic_year_map.get(
                        year_name
                    )

                    if not teacher_obj:

                        raise ValueError(
                            f"Teacher {row['teacher_id']} not found."
                        )

                    if not class_obj:

                        raise ValueError(
                            f"Class {row['class_id']} not found."
                        )

                    if not division_obj:

                        raise ValueError(
                            f"Division {row['section_id']} not found."
                        )

                    if not academic_year_obj:

                        raise ValueError(
                            f"Academic year {year_name} not found."
                        )

                    # Match exact subject allocation.
                    subject_key = (
                        row["sm_id"],
                        row["class_id"],
                        row["section_id"],
                        row["teacher_id"],
                        year_name
                    )

                    subject_obj = self.subject_map.get(
                        subject_key
                    )

                    homework_obj, created = (
                        Homework.objects.update_or_create(

                            school=school,
                            source_homework_id=source_id,

                            defaults={
                                "teacher": teacher_obj,
                                "class_ref": class_obj,
                                "division": division_obj,
                                "subject_master": subject_master_obj,
                                "subject": subject_obj,
                                "source_sm_id": row["sm_id"],
                                "academic_year": academic_year_obj,
                                "description": row["description"],
                                "start_date": row["start_date"],
                                "end_date": row["end_date"],
                                "publish_date": row["publish_date"],
                                "publish": row["publish"],
                            }
                        )
                    )

                    self.log_sync(
                        school,
                        "homework",
                        source_id,
                        "homework",
                        homework_obj.id,
                        "INSERT" if created else "UPDATE",
                        "SUCCESS"
                    )

                except Exception as error:

                    self.log_failure(
                        school,
                        "homework",
                        source_id,
                        "homework",
                        error
                    )

        self.stdout.write(
            self.style.SUCCESS("Homework sync completed.")
        )

    # =====================================================
    # 6. HOMEWORK COMMENTS
    # Source: homework_comments
    # =====================================================

    def sync_homework_comments(self, school):

        if not self.should_run_pillar(
            HomeworkComment, school, "Homework Comments"
        ):
            return

        self.stdout.write(
            self.style.WARNING("6. Syncing homework comments...")
        )

        homework_map = {
            obj.source_homework_id: obj
            for obj in Homework.objects.filter(
                school=school
            )
        }

        query = """
            SELECT
                comment_id,
                homework_id,
                student_id,
                parent_id,
                homework_status,
                `comment`,
                parent_comment
            FROM homework_comments
        """

        for chunk in self.fetch_in_chunks(query):

            for row in chunk:

                source_id = row["comment_id"]

                try:

                    homework_obj = homework_map.get(
                        row["homework_id"]
                    )

                    student_obj = self.student_map.get(
                        str(row["student_id"])
                    )

                    parent_obj = None

                    if row["parent_id"] is not None:

                        parent_obj = self.parent_map.get(
                            str(row["parent_id"])
                        )

                    if not homework_obj:

                        raise ValueError(
                            f"Homework {row['homework_id']} not found."
                        )

                    if not student_obj:

                        raise ValueError(
                            f"Student {row['student_id']} not found."
                        )

                    comment_obj, created = (
                        HomeworkComment.objects.update_or_create(

                            school=school,
                            source_comment_id=source_id,

                            defaults={
                                "homework": homework_obj,
                                "student": student_obj,
                                "parent": parent_obj,
                                "homework_status": row["homework_status"],
                                "comment": row["comment"],
                                "parent_comment": row["parent_comment"],
                            }
                        )
                    )

                    self.log_sync(
                        school,
                        "homework_comments",
                        source_id,
                        "homework_comments",
                        comment_obj.id,
                        "INSERT" if created else "UPDATE",
                        "SUCCESS"
                    )

                except Exception as error:

                    self.log_failure(
                        school,
                        "homework_comments",
                        source_id,
                        "homework_comments",
                        error
                    )

        self.stdout.write(
            self.style.SUCCESS("Homework comments sync completed.")
        )

    # =====================================================
    # MAIN HANDLER
    # =====================================================

    def handle(self, *args, **options):

        try:

            self.stdout.write(
                self.style.WARNING(
                    "Starting Teacher Dashboard and Homework ETL..."
                )
            )

            # 1. Identify the correct school.
            school_obj = self.get_school(
                options.get("school_short_name")
            )

            # 2. Load existing PostgreSQL relationships.
            self.load_mappings(school_obj)

            # 3. Teacher profile.
            self.sync_teacher_profiles(school_obj)

            # 4. Teacher period allocation.
            self.sync_teacher_period_allocation(school_obj)

            # 5. Teacher remarks.
            self.sync_teacher_remarks(school_obj)

            # 6. Overall timetable.
            self.sync_timetable(school_obj)

            # 7. Homework.
            self.sync_homework(school_obj)

            # 8. Homework comments.
            self.sync_homework_comments(school_obj)

            self.stdout.write(
                self.style.SUCCESS(
                    "Teacher Dashboard and Homework ETL completed."
                )
            )

        except Exception as error:

            self.stdout.write(
                self.style.ERROR(
                    f"Teacher Dashboard ETL failed: {error}"
                )
            )

            raise

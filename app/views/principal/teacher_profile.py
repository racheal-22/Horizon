from django.db.models import Exists, F, OuterRef, Q

from app.models import Division, Teacher, User
from app.views.principal import dataset as ds
from app.views.principal.dashboard import finish, login_required
from app.views.teacher.dashboard import school_subject_assignments, teacher_profile_for


@login_required
def teacher_profile(request):
    school_id = request.principal.school_id
    years, active_year = ds.academic_years(school_id)
    filters = ds.Filters(request.GET, active_year, years)
    year = next((option for option in years if str(option.pk) == filters.year), None)

    divisions = Division.objects.filter(
        Q(school_id=school_id) | Q(school__isnull=True),
        academic_year=year,
        class_ref__school_id=school_id,
    ).select_related("class_ref")
    classes = {str(division.class_ref_id): division.class_ref for division in divisions}
    if filters.cls not in classes:
        filters.cls = ""

    division_choices = {
        str(division.pk): division
        for division in divisions
        if not filters.cls or str(division.class_ref_id) == filters.cls
    }
    if filters.div not in division_choices:
        filters.div = ""

    assignments = school_subject_assignments(school_id).filter(
        academic_year=year,
        division__academic_year=year,
        class_ref_id=F("division__class_ref_id"),
        division_id__in=[division.pk for division in division_choices.values()],
    )
    if filters.div:
        assignments = assignments.filter(division_id=division_choices[filters.div].pk)

    teacher_accounts = User.objects.filter(
        Q(reg_id=OuterRef("teacher_id"))
        | (Q(reg_id__isnull=True, email__iexact=OuterRef("email")) & ~Q(email="")),
        school_id=school_id,
        role="T",
    )
    teachers = list(Teacher.objects.filter(
        Exists(teacher_accounts),
        school_id=school_id,
        is_delete="N",
        pk__in=assignments.values("teacher_id"),
    ).order_by("name", "pk"))
    selected_teacher = next(
        (teacher for teacher in teachers if str(teacher.pk) == request.GET.get("teacher")),
        None,
    )
    ctx = teacher_profile_for(request.GET, selected_teacher, selected_year=year) if selected_teacher else {}
    ctx.update({
        "F": filters,
        "years": years,
        "principal_profile": True,
        "replace_empty_homework": ctx.get("homework_counts", {}).get("total") == 0,
        "profile_class_choices": sorted(
            classes.values(), key=lambda cls: (ds.natural(cls.name), cls.stream or "", cls.pk)
        ),
        "profile_division_choices": sorted(
            division_choices.values(),
            key=lambda div: (ds.natural(div.class_ref.name), ds.natural(div.name), div.pk),
        ),
        "profile_teacher_choices": teachers,
    })
    return finish(
        request, "teacher_profile", "principal/teacher_profile.html",
        ctx, {"unmapped_marks": 0}, filters,
    )

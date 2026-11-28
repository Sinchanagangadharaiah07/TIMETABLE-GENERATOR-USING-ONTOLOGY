"""Institution-scoped faculty workload and timetable quality report APIs."""

from flask import Blueprint, current_app, jsonify, request, send_file
from flask_jwt_extended import get_jwt, jwt_required

from api.utils import require_admin
from reports.report_service import (
    ReportFilterError,
    ReportNotFoundError,
    generate_faculty_workload_excel,
    generate_timetable_accuracy_excel,
    get_faculty_workload_report,
    get_report_options,
    get_timetable_accuracy_report,
)

reports_bp = Blueprint("reports", __name__)


def _report_arguments():
    return {
        "department_id": request.args.get("department_id") or None,
        "semester_id": request.args.get("semester_id") or None,
        "academic_year": request.args.get("academic_year") or None,
        "timetable_id": request.args.get("timetable_id") or None,
    }


def _weights():
    return (
        current_app.config.get("REPORT_HARD_WEIGHT", 0.8),
        current_app.config.get("REPORT_SOFT_WEIGHT", 0.2),
    )


def _report_error(error):
    status = 400 if isinstance(error, ReportFilterError) else 404
    return jsonify({"error": str(error)}), status


@reports_bp.route("/options", methods=["GET"])
@jwt_required()
@require_admin
def report_options():
    institution_id = get_jwt().get("institution_id")
    if not institution_id:
        return jsonify({"error": "Institution context is missing from the session."}), 400
    return jsonify(get_report_options(institution_id)), 200


@reports_bp.route("/faculty-workload", methods=["GET"])
@jwt_required()
@require_admin
def faculty_workload_report():
    institution_id = get_jwt().get("institution_id")
    if not institution_id:
        return jsonify({"error": "Institution context is missing from the session."}), 400
    hard_weight, soft_weight = _weights()
    try:
        report = get_faculty_workload_report(
            institution_id,
            **_report_arguments(),
            hard_weight=hard_weight,
            soft_weight=soft_weight,
        )
    except (ReportFilterError, ReportNotFoundError) as error:
        return _report_error(error)
    return jsonify(report), 200


@reports_bp.route("/faculty-workload/<faculty_id>", methods=["GET"])
@jwt_required()
@require_admin
def faculty_workload_detail(faculty_id):
    institution_id = get_jwt().get("institution_id")
    if not institution_id:
        return jsonify({"error": "Institution context is missing from the session."}), 400
    hard_weight, soft_weight = _weights()
    try:
        report = get_faculty_workload_report(
            institution_id,
            teacher_id=faculty_id,
            **_report_arguments(),
            hard_weight=hard_weight,
            soft_weight=soft_weight,
        )
    except (ReportFilterError, ReportNotFoundError) as error:
        return _report_error(error)
    return jsonify(report), 200


@reports_bp.route("/timetable-accuracy", methods=["GET"])
@jwt_required()
@require_admin
def timetable_accuracy_report():
    institution_id = get_jwt().get("institution_id")
    if not institution_id:
        return jsonify({"error": "Institution context is missing from the session."}), 400
    hard_weight, soft_weight = _weights()
    try:
        report = get_timetable_accuracy_report(
            institution_id,
            **_report_arguments(),
            hard_weight=hard_weight,
            soft_weight=soft_weight,
        )
    except (ReportFilterError, ReportNotFoundError) as error:
        return _report_error(error)
    return jsonify(report), 200


@reports_bp.route("/timetable-accuracy/violations", methods=["GET"])
@jwt_required()
@require_admin
def timetable_accuracy_violations():
    institution_id = get_jwt().get("institution_id")
    if not institution_id:
        return jsonify({"error": "Institution context is missing from the session."}), 400
    hard_weight, soft_weight = _weights()
    try:
        report = get_timetable_accuracy_report(
            institution_id,
            **_report_arguments(),
            hard_weight=hard_weight,
            soft_weight=soft_weight,
        )
    except (ReportFilterError, ReportNotFoundError) as error:
        return _report_error(error)
    return jsonify({
        "generated_at": report["generated_at"],
        "filters": report["filters"],
        "summary": report["summary"],
        "violations": report["violations"],
    }), 200


@reports_bp.route("/export/faculty-workload", methods=["GET"])
@jwt_required()
@require_admin
def export_faculty_workload():
    institution_id = get_jwt().get("institution_id")
    if not institution_id:
        return jsonify({"error": "Institution context is missing from the session."}), 400
    hard_weight, soft_weight = _weights()
    try:
        report = get_faculty_workload_report(
            institution_id,
            **_report_arguments(),
            hard_weight=hard_weight,
            soft_weight=soft_weight,
        )
        excel_buffer = generate_faculty_workload_excel(report)
    except (ReportFilterError, ReportNotFoundError) as error:
        return _report_error(error)
    return send_file(
        excel_buffer,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="faculty_workload_report.xlsx",
    )


@reports_bp.route("/export/timetable-accuracy", methods=["GET"])
@jwt_required()
@require_admin
def export_timetable_accuracy():
    institution_id = get_jwt().get("institution_id")
    if not institution_id:
        return jsonify({"error": "Institution context is missing from the session."}), 400
    hard_weight, soft_weight = _weights()
    try:
        report = get_timetable_accuracy_report(
            institution_id,
            **_report_arguments(),
            hard_weight=hard_weight,
            soft_weight=soft_weight,
        )
        excel_buffer = generate_timetable_accuracy_excel(report)
    except (ReportFilterError, ReportNotFoundError) as error:
        return _report_error(error)
    return send_file(
        excel_buffer,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="timetable_accuracy_report.xlsx",
    )

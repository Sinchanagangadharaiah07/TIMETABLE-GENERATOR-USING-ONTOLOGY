from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from api.utils import require_admin
from ml.prediction import SchedulingMLGuide
from ml.training import get_status, prepare_real_dataset, train_model, load_history, METADATA_PATH

ml_bp = Blueprint('ml', __name__)


@ml_bp.route('/status', methods=['GET'])
@jwt_required()
def ml_status():
    return jsonify(get_status()), 200


@ml_bp.route('/dataset', methods=['GET'])
@jwt_required()
def ml_dataset():
    result = prepare_real_dataset()
    if result['status'] == 'insufficient':
        return jsonify(result), 200
    return jsonify(result), 200


@ml_bp.route('/evaluation', methods=['GET'])
@jwt_required()
def ml_evaluation():
    status = get_status()
    metadata = status.get('metadata') or {}
    return jsonify({
        'model_available': status['model_available'],
        'model_version': metadata.get('model_version'),
        'algorithm': metadata.get('algorithm'),
        'metrics': metadata.get('metrics'),
        'trained_at': metadata.get('trained_at'),
        'dataset_status': status.get('dataset_status') or metadata.get('dataset_status'),
        'training_history': status.get('training_history', []),
    }), 200


@ml_bp.route('/train', methods=['POST'])
@jwt_required()
@require_admin
def ml_train():
    try:
        result = train_model()
        code = 200 if result['status'] in {'trained', 'insufficient', 'rejected'} else 500
        return jsonify(result), code
    except Exception as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@ml_bp.route('/retrain', methods=['POST'])
@jwt_required()
@require_admin
def ml_retrain():
    try:
        result = train_model()
        code = 200 if result['status'] in {'trained', 'insufficient', 'rejected'} else 500
        return jsonify(result), code
    except Exception as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@ml_bp.route('/recommendations', methods=['POST'])
@jwt_required()
def ml_recommendations():
    data = request.get_json(silent=True) or {}
    guide = SchedulingMLGuide()
    if data.get('subject'):
        result = guide.recommend_teacher_role(data['subject'])
    else:
        result = guide.recommend_slots(
            data.get('subject_type', ''),
            data.get('day', ''),
            data.get('time_slot', ''),
        )
    return jsonify(result), 200


@ml_bp.route('/details', methods=['GET'])
@jwt_required()
def ml_details():
    status = get_status()
    metadata = status.get('metadata') or {}
    return jsonify({
        'model_available': status['model_available'],
        'model_version': metadata.get('model_version'),
        'algorithm': metadata.get('algorithm'),
        'training_date': metadata.get('trained_at'),
        'last_successful_training': metadata.get('trained_at'),
        'training_dataset_size': metadata.get('training_dataset_size'),
        'number_of_features': metadata.get('feature_count'),
        'feature_columns': metadata.get('feature_columns', []),
        'metrics': metadata.get('metrics'),
        'model_file': metadata.get('model_file'),
    }), 200

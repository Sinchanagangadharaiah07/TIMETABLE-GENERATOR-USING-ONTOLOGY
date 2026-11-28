import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ml.training import prepare_real_dataset, train_model, get_status


def test_real_dataset_preparation():
    result = prepare_real_dataset()
    assert result['status'] in {'ready', 'insufficient'}
    assert isinstance(result['records'], int)


def test_training_or_explicit_insufficient_result():
    result = train_model()
    assert result['status'] in {'trained', 'insufficient', 'rejected'}
    if result['status'] == 'trained':
        assert result['metrics']['test_samples'] > 0
        assert 0 <= result['metrics']['accuracy'] <= 1


def test_status_reports_model_availability():
    status = get_status()
    assert isinstance(status['model_available'], bool)
    assert 'training_dataset_size' in status

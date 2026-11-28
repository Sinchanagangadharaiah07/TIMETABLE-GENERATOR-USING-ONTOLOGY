import React, { useCallback, useEffect, useState } from 'react';
import { apiFetch } from '../lib/api';
import { FiActivity, FiDatabase, FiRefreshCw, FiTrendingUp } from 'react-icons/fi';

export default function MLModelManagement() {
  const [status, setStatus] = useState(null);
  const [evaluation, setEvaluation] = useState(null);
  const [details, setDetails] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      const [statusData, evaluationData, detailsData] = await Promise.all([
        apiFetch('/api/ml/status'),
        apiFetch('/api/ml/evaluation'),
        apiFetch('/api/ml/details'),
      ]);
      setStatus(statusData);
      setEvaluation(evaluationData);
      setDetails(detailsData);
      setError('');
    } catch (err) {
      setError(err.message || 'Could not load ML model information.');
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const train = async (retrain = false) => {
    setBusy(true);
    setError('');
    try {
      const data = await apiFetch(retrain ? '/api/ml/retrain' : '/api/ml/train', { method: 'POST' });
      if (data.status === 'insufficient') {
        setError(data.dataset?.reason || 'Insufficient validated historical data.');
      } else if (data.status === 'rejected') {
        setError(data.reason || 'The candidate model was rejected.');
      }
      await refresh();
    } catch (err) {
      setError(err.message || 'Training failed.');
    } finally {
      setBusy(false);
    }
  };

  const metrics = evaluation?.metrics || details?.metrics || null;
  const dataset = status?.dataset_status || {};

  return (
    <section className="ml-model-section">
      <div className="panel-header">
        <div>
          <span className="welcome-kicker">Machine Learning</span>
          <h2>ML Model Management</h2>
        </div>
        <button className="icon-button" type="button" onClick={refresh} title="Refresh model status"><FiRefreshCw /></button>
      </div>

      {error ? <div className="page-error">{error}</div> : null}

      <div className="stats-grid">
        <article className="stat-card"><FiActivity /><span>Training status</span><strong>{status?.status || 'loading'}</strong></article>
        <article className="stat-card"><FiDatabase /><span>Validated records</span><strong>{status?.training_dataset_size ?? '—'}</strong></article>
        <article className="stat-card"><FiTrendingUp /><span>Algorithm</span><strong>{details?.algorithm || 'Not trained'}</strong></article>
        <article className="stat-card"><FiActivity /><span>Test accuracy</span><strong>{metrics?.accuracy == null ? 'Unavailable' : `${(metrics.accuracy * 100).toFixed(1)}%`}</strong></article>
      </div>

      <div className="panel">
        <h3>Model details</h3>
        <p><strong>Model availability:</strong> {status?.model_available ? 'Available' : 'Unavailable'}</p>
        <p><strong>Model version:</strong> {details?.model_version || 'None'}</p>
        <p><strong>Features:</strong> {details?.number_of_features ?? '—'}</p>
        <p><strong>Training date:</strong> {details?.training_date || 'Not trained'}</p>
        <p><strong>Dataset limitation:</strong> {dataset.reason || 'None reported'}</p>
        {metrics ? (
          <p><strong>Precision / Recall / F1:</strong> {(metrics.precision * 100).toFixed(1)}% / {(metrics.recall * 100).toFixed(1)}% / {(metrics.f1_score * 100).toFixed(1)}% &nbsp;|&nbsp; Baseline: {(metrics.baseline_accuracy * 100).toFixed(1)}%</p>
        ) : null}
      </div>

      <div className="panel-actions">
        <button className="btn-primary" type="button" disabled={busy} onClick={() => train(false)}>{busy ? 'Training…' : 'Train Model'}</button>
        <button className="btn-secondary" type="button" disabled={busy} onClick={() => train(true)}>Retrain Model</button>
        <button className="btn-secondary" type="button" onClick={() => apiFetch('/api/ml/evaluation').then(setEvaluation)}>View Evaluation</button>
        <button className="btn-secondary" type="button" onClick={() => apiFetch('/api/ml/dataset').then((data) => setStatus((old) => ({ ...old, dataset_status: data })))}>View Training Dataset</button>
        <button className="btn-secondary" type="button" onClick={refresh}>View Model Details</button>
      </div>
    </section>
  );
}

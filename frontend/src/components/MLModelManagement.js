import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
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
  const dataset = status?.dataset_status || evaluation?.dataset_status || {};

  const frequencyData = useMemo(() => {
    const classEntries = Object.entries(dataset.class_counts || {}).map(([name, count]) => ({
      name: `Role: ${name}`,
      count,
    }));
    const semEntries = Object.entries(dataset.semester_counts || {}).map(([sem, count]) => ({
      name: `Sem ${sem}`,
      count,
    }));
    return [...classEntries, ...semEntries];
  }, [dataset.class_counts, dataset.semester_counts]);

  const metricChartData = useMemo(() => {
    if (!metrics) return [];
    const items = [
      { metric: 'Test Acc', value: Number(((metrics.accuracy || 0) * 100).toFixed(1)) },
      { metric: 'Precision', value: Number(((metrics.precision || 0) * 100).toFixed(1)) },
      { metric: 'Recall', value: Number(((metrics.recall || 0) * 100).toFixed(1)) },
      { metric: 'F1 Score', value: Number(((metrics.f1_score || 0) * 100).toFixed(1)) },
      { metric: 'Baseline', value: Number(((metrics.baseline_accuracy || 0) * 100).toFixed(1)) },
    ];
    if (metrics.cv_accuracy != null) {
      items.splice(1, 0, { metric: 'CV Acc', value: Number((metrics.cv_accuracy * 100).toFixed(1)) });
    }
    return items;
  }, [metrics]);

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
        <article className="stat-card"><FiDatabase /><span>Validated records</span><strong>{status?.training_dataset_size ?? '-'}</strong></article>
        <article className="stat-card"><FiTrendingUp /><span>Algorithm</span><strong>{details?.algorithm || 'Not trained'}</strong></article>
        <article className="stat-card"><FiActivity /><span>Test accuracy</span><strong>{metrics?.accuracy == null ? 'Unavailable' : `${(metrics.accuracy * 100).toFixed(1)}%`}</strong></article>
      </div>

      <div className="panel">
        <h3>Model details</h3>
        <p><strong>Model availability:</strong> {status?.model_available ? 'Available' : 'Unavailable'}</p>
        <p><strong>Model version:</strong> {details?.model_version || 'None'}</p>
        <p><strong>Features:</strong> {details?.number_of_features ?? '-'}</p>
        <p><strong>Training date:</strong> {details?.training_date || 'Not trained'}</p>
        <p><strong>Dataset status:</strong> {dataset.reason || 'Ready for training'}</p>
        {metrics ? (
          <p>
            <strong>Precision / Recall / F1:</strong> {(metrics.precision * 100).toFixed(1)}% / {(metrics.recall * 100).toFixed(1)}% / {(metrics.f1_score * 100).toFixed(1)}%
            {metrics.cv_accuracy != null ? ` | CV Accuracy: ${(metrics.cv_accuracy * 100).toFixed(1)}%` : ''}
            {' '}| Baseline: {(metrics.baseline_accuracy * 100).toFixed(1)}%
          </p>
        ) : null}
      </div>

      <div className="report-chart-grid" style={{ marginBottom: 16 }}>
        <section className="report-panel">
          <div className="report-panel-heading">
            <h3>Dataset frequency distribution</h3>
            <p>Training samples by role and semester</p>
          </div>
          {frequencyData.length ? (
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={frequencyData}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="name" />
                <YAxis allowDecimals={false} />
                <Tooltip />
                <Bar dataKey="count" name="Records" fill="#2563eb" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          ) : <div className="report-chart-empty">No dataset frequency records available.</div>}
        </section>

        <section className="report-panel">
          <div className="report-panel-heading">
            <h3>Model evaluation metrics</h3>
            <p>Model performance (%) compared with majority baseline</p>
          </div>
          {metricChartData.length ? (
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={metricChartData}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="metric" />
                <YAxis domain={[0, 100]} unit="%" />
                <Tooltip formatter={(value) => `${value}%`} />
                <Legend />
                <Bar dataKey="value" name="Score (%)" fill="#7c3aed" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          ) : <div className="report-chart-empty">Train the model to view evaluation metrics.</div>}
        </section>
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

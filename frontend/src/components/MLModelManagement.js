import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiFetch } from '../lib/api';
import { FiActivity, FiDatabase, FiRefreshCw } from 'react-icons/fi';

export default function MLModelManagement() {
  const [status, setStatus] = useState(null);
  const [evaluation, setEvaluation] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      const [statusData, evaluationData] = await Promise.all([
        apiFetch('/api/ml/status'),
        apiFetch('/api/ml/evaluation'),
      ]);
      setStatus(statusData);
      setEvaluation(evaluationData);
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

  const metrics = evaluation?.metrics || null;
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
        <article className="stat-card"><FiActivity /><span>Test accuracy</span><strong>{metrics?.accuracy == null ? 'Unavailable' : `${(metrics.accuracy * 100).toFixed(1)}%`}</strong></article>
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
      </div>

      <div className="panel-actions">
        <button className="btn-primary" type="button" disabled={busy} onClick={() => train(false)}>{busy ? 'Training…' : 'Train Model'}</button>
        <button className="btn-secondary" type="button" disabled={busy} onClick={() => train(true)}>Retrain Model</button>
        <button className="btn-secondary" type="button" onClick={() => apiFetch('/api/ml/evaluation').then(setEvaluation)}>View Evaluation</button>
        <button className="btn-secondary" type="button" onClick={() => apiFetch('/api/ml/dataset').then((data) => setStatus((old) => ({ ...old, dataset_status: data })))}>View Training Dataset</button>
      </div>
    </section>
  );
}

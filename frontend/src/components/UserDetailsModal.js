import React, { useCallback, useState, useEffect } from 'react';
import Modal from './Modal';
import { apiFetch } from '../lib/api';

const formatRole = (role) => (role === 'admin' ? 'Admin' : 'Teacher');
const emptyText = 'Not configured';
const formatHours = (value) => (value == null ? emptyText : `${Number(value).toFixed(1)} h/week`);
const workloadStatusClass = (status) => (status === 'Underloaded'
  ? 'underloaded'
  : status === 'Normal Load'
    ? 'normal-load'
    : status === 'Overloaded'
      ? 'overloaded'
      : 'cannot-determine');
const weekDays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'];

const UserDetailsModal = ({ isOpen, onClose, userId, currentUser, onRoleChange, onResetPassword, onDeleteUser, onUserUpdated }) => {
  const [user, setUser] = useState(null);
  const [teacherWorkload, setTeacherWorkload] = useState(null);
  const [teacherWorkloadLoading, setTeacherWorkloadLoading] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [newRole, setNewRole] = useState('');
  const [profileForm, setProfileForm] = useState({
    first_name: '',
    last_name: '',
    email: '',
  });
  const [editMode, setEditMode] = useState(false);
  const [isSavingProfile, setIsSavingProfile] = useState(false);
  const [isResetting, setIsResetting] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [isSavingAvailability, setIsSavingAvailability] = useState(false);
  const [activeDetailTab, setActiveDetailTab] = useState('overview');
  const [availabilityForm, setAvailabilityForm] = useState({
    available_time: '09:00-17:00',
    preferred_slots: '',
    preference: 'morning',
    max_classes_per_day: 6,
    available_days: weekDays,
    lab_preference: false,
    unavailable_slots: '',
  });
  const [openSections, setOpenSections] = useState({
    subjects: true,
    availability: true,
    workload: false,
    admin: false,
  });

  const [editingMapping, setEditingMapping] = useState(false);
  const [mappingCatalog, setMappingCatalog] = useState([]);
  const [departmentsList, setDepartmentsList] = useState([]);
  const [semestersList, setSemestersList] = useState([]);
  const [mappingSemesterFilter, setMappingSemesterFilter] = useState('');
  const [mappingForm, setMappingForm] = useState({
    employee_id: '',
    designation: '',
    phone: '',
    department_id: '',
    weekly_workload: 20,
    max_classes_per_day: 4,
    lab_capability: true,
    status: 'active',
    subject_ids: [],
  });
  const [savingMapping, setSavingMapping] = useState(false);
  const [mappingMessage, setMappingMessage] = useState('');
  const [mappingError, setMappingError] = useState('');

  const fetchUserDetails = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const userData = await apiFetch(`/api/admin/users/${userId}`);
      setUser(userData);
    } catch (err) {
      setError(err.message || 'Failed to load user details');
    } finally {
      setLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    if (isOpen && userId) {
      fetchUserDetails();
    }
  }, [fetchUserDetails, isOpen, userId]);

  useEffect(() => {
    const teacherId = user?.teacher_profile?.id;
    if (!isOpen || !teacherId || user?.role !== 'teacher') {
      setTeacherWorkload(null);
      return undefined;
    }
    let active = true;
    setTeacherWorkloadLoading(true);
    apiFetch(`/api/teachers/${teacherId}/workload`)
      .then((summary) => { if (active) setTeacherWorkload(summary); })
      .catch(() => { if (active) setTeacherWorkload(null); })
      .finally(() => { if (active) setTeacherWorkloadLoading(false); });
    return () => { active = false; };
  }, [isOpen, user?.role, user?.teacher_profile?.id]);

  useEffect(() => {
    if (user) {
      setNewRole(user.role);
      setProfileForm({
        first_name: user.first_name || '',
        last_name: user.last_name || '',
        email: user.email || '',
      });
      setEditMode(false);
      const profile = user.teacher_profile || {};
      setAvailabilityForm({
        available_time: profile.available_time || '09:00-17:00',
        preferred_slots: (profile.preferred_slots || []).join(', '),
        preference: profile.prefers_evening ? 'evening' : profile.prefers_morning ? 'morning' : 'none',
        max_classes_per_day: profile.max_classes_per_day || 6,
        available_days: profile.available_days || weekDays,
        lab_preference: Boolean(profile.lab_preference),
        unavailable_slots: (profile.unavailable_slots || []).map((slot) => (
          `${slot.day_of_week} ${slot.start_time || ''}-${slot.end_time || ''}${slot.reason ? ` ${slot.reason}` : ''}`
        )).join('\n'),
      });
      setActiveDetailTab('overview');
      setEditingMapping(false);
      setMappingMessage('');
      setMappingError('');
    }
  }, [user]);

  const openSubjectMappingEditor = async () => {
    if (!user?.teacher_profile?.id) return;
    setMappingError('');
    setMappingMessage('');
    const profile = user.teacher_profile || {};
    const deptId = profile.department_id || '';
    setMappingForm({
      employee_id: profile.employee_id || '',
      designation: profile.designation || 'Assistant Professor',
      phone: profile.phone || '',
      department_id: deptId,
      weekly_workload: profile.weekly_workload ?? 20,
      max_classes_per_day: profile.max_classes_per_day ?? 4,
      lab_capability: Boolean(profile.lab_capability),
      status: profile.status || (user.is_active ? 'active' : 'inactive'),
      subject_ids: (profile.subjects || []).map((s) => s.id),
    });
    setEditingMapping(true);
    try {
      const [lookup, catalog] = await Promise.all([
        apiFetch('/api/admin/lookup-options'),
        apiFetch(`/api/teachers/subjects-catalog${deptId ? `?department_id=${encodeURIComponent(deptId)}` : ''}`),
      ]);
      setDepartmentsList(lookup?.departments || []);
      setSemestersList(lookup?.semesters || []);
      setMappingCatalog(Array.isArray(catalog) ? catalog : []);
    } catch (err) {
      setMappingError(err.message || 'Failed to load subject catalog.');
    }
  };

  const handleMappingDeptChange = async (newDeptId) => {
    setMappingForm((prev) => ({ ...prev, department_id: newDeptId, subject_ids: [] }));
    try {
      const catalog = await apiFetch(
        `/api/teachers/subjects-catalog${newDeptId ? `?department_id=${encodeURIComponent(newDeptId)}` : ''}`,
      );
      setMappingCatalog(Array.isArray(catalog) ? catalog : []);
    } catch {
      setMappingCatalog([]);
    }
  };

  const toggleMappingSubject = (subject) => {
    setMappingError('');
    setMappingForm((prev) => {
      const exists = prev.subject_ids.includes(subject.id);
      if (exists) {
        return { ...prev, subject_ids: prev.subject_ids.filter((id) => id !== subject.id) };
      }
      if (!prev.lab_capability && subject.requires_lab) {
        setMappingError(`Cannot assign lab subject ${subject.code} when Lab Capability is No.`);
        return prev;
      }
      return { ...prev, subject_ids: [...prev.subject_ids, subject.id] };
    });
  };

  const saveSubjectMapping = async () => {
    if (!user?.teacher_profile?.id) return;
    setSavingMapping(true);
    setMappingError('');
    setMappingMessage('');
    try {
      const updated = await apiFetch(`/api/teachers/${user.teacher_profile.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          employee_id: mappingForm.employee_id.trim(),
          designation: mappingForm.designation.trim(),
          phone: mappingForm.phone.trim(),
          department_id: mappingForm.department_id,
          weekly_workload: Number(mappingForm.weekly_workload),
          max_classes_per_day: Number(mappingForm.max_classes_per_day),
          lab_capability: mappingForm.lab_capability,
          status: mappingForm.status,
          subject_ids: mappingForm.subject_ids,
        }),
      });
      setEditingMapping(false);
      const clashWarn = updated?.validation?.clash_count > 0
        ? ` Warning: ${updated.validation.clash_count} timetable clash(es) detected.`
        : '';
      const loadWarn = updated?.validation?.overloaded
        ? ' Note: Assigned hours exceed weekly limit.'
        : '';
      setMappingMessage(`Subject mapping and faculty details updated.${clashWarn}${loadWarn}`);
      await fetchUserDetails();
      if (typeof onUserUpdated === 'function') {
        onUserUpdated({ ...user, is_active: mappingForm.status === 'active' });
      }
    } catch (err) {
      setMappingError(err.message || 'Failed to save subject mapping.');
    } finally {
      setSavingMapping(false);
    }
  };

  const handleRoleChange = async () => {
    if (!user || !canEditRole) return;
    try {
      await onRoleChange(user.id, newRole);
      // Refresh user data
      await fetchUserDetails();
    } catch (error) {
      console.error('Failed to update role:', error);
    }
  };

  const handleProfileChange = (event) => {
    const { name, value } = event.target;
    setProfileForm((previous) => ({ ...previous, [name]: value }));
  };

  const saveProfile = async () => {
    if (!user || !canEditProfile) return;
    setError('');
    setIsSavingProfile(true);
    try {
      const data = await apiFetch(`/api/admin/users/${user.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(profileForm),
      });
      setUser(data.user);
      setEditMode(false);
      if (typeof onUserUpdated === 'function') {
        onUserUpdated(data.user);
      }
    } catch (err) {
      setError(err.message || 'Failed to save profile details');
    } finally {
      setIsSavingProfile(false);
    }
  };

  const handleResetPassword = async () => {
    if (!user || !canResetPassword) return;
    setIsResetting(true);
    try {
      await onResetPassword(user.id);
      // Refresh user data
      await fetchUserDetails();
    } catch (error) {
      console.error('Failed to reset password:', error);
    } finally {
      setIsResetting(false);
    }
  };

  const handleDelete = async () => {
    if (!user || !canDelete || !window.confirm(`Are you sure you want to delete ${user.first_name} ${user.last_name}?`)) return;
    setIsDeleting(true);
    try {
      await onDeleteUser(user.id);
      onClose();
    } catch (error) {
      console.error('Failed to delete user:', error);
    } finally {
      setIsDeleting(false);
    }
  };

  if (!isOpen) return null;

  if (loading) {
    return (
      <Modal isOpen={isOpen} onClose={onClose} title="Loading..." size="small">
        <div style={{ textAlign: 'center', padding: '20px' }}>
          Loading user details...
        </div>
      </Modal>
    );
  }

  if (error) {
    return (
      <Modal isOpen={isOpen} onClose={onClose} title="Error" size="small">
        <div style={{ color: 'red', padding: '20px' }}>
          {error}
        </div>
      </Modal>
    );
  }

  if (!user) return null;

  const isAdmin = currentUser?.role === 'admin';
  const isCurrentUser = currentUser?.id === user.id;
  const canViewDetails = isAdmin || isCurrentUser;
  const canEditProfile = isAdmin || isCurrentUser;
  const canEditRole = isAdmin && !isCurrentUser;
  const canResetPassword = isAdmin;
  const canDelete = isAdmin && !isCurrentUser;

  if (!canViewDetails) {
    return (
      <Modal isOpen={isOpen} onClose={onClose} title="Access Denied" size="small">
        <p>You don't have permission to view this user's details.</p>
      </Modal>
    );
  }

  const teacherProfile = user.teacher_profile || {};
  const isTeacher = user.role === 'teacher';
  const canEditPreferences = isTeacher && canViewDetails;
  const fullName = `${user.first_name || ''} ${user.last_name || ''}`.trim();
  const subjects = teacherProfile.subjects || [];
  const preferredSubjects = teacherProfile.preferred_subjects || [];
  const unavailableSlots = teacherProfile.unavailable_slots || [];
  const availableDays = teacherProfile.available_days || [];
  const semesters = teacherProfile.semesters || [];
  const assignedSections = teacherProfile.assigned_sections || [];
  const toggleSection = (section) => {
    setOpenSections((previous) => ({ ...previous, [section]: !previous[section] }));
  };

  const handleAvailabilityChange = (event) => {
    const { name, value, type, checked } = event.target;
    setAvailabilityForm((previous) => ({
      ...previous,
      [name]: type === 'checkbox' ? checked : value,
    }));
  };

  const toggleAvailableDay = (day) => {
    setAvailabilityForm((previous) => {
      const days = new Set(previous.available_days);
      if (days.has(day)) {
        days.delete(day);
      } else {
        days.add(day);
      }
      return { ...previous, available_days: Array.from(days) };
    });
  };

  const saveAvailability = async () => {
    if (!user?.teacher_profile?.id) {
      return;
    }
    setIsSavingAvailability(true);
    setError('');
    try {
      const data = await apiFetch(`/api/teacher/${user.teacher_profile.id}/availability`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          available_time: availabilityForm.available_time,
          preferred_slots: availabilityForm.preferred_slots.split(',').map((slot) => slot.trim()).filter(Boolean),
          prefers_morning: availabilityForm.preference === 'morning',
          prefers_evening: availabilityForm.preference === 'evening',
          max_classes_per_day: availabilityForm.max_classes_per_day,
          available_days: availabilityForm.available_days,
          lab_preference: availabilityForm.lab_preference,
          unavailable_slots_text: availabilityForm.unavailable_slots,
        }),
      });
      setUser((previous) => ({ ...previous, teacher_profile: data }));
    } catch (err) {
      setError(err.message || 'Failed to update availability');
    } finally {
      setIsSavingAvailability(false);
    }
  };

  const renderTags = (items, getLabel, className = 'detail-chip') => {
    if (!items.length) {
      return <span className="muted-text">{emptyText}</span>;
    }
    return (
      <div className="chip-cloud">
        {items.map((item) => (
          <span key={typeof item === 'string' ? item : item.id || getLabel(item)} className={className}>
            {getLabel(item)}
          </span>
        ))}
      </div>
    );
  };

  return (
    <Modal isOpen={isOpen} onClose={onClose} title={isTeacher ? 'Teacher Details' : 'User Details'} size="large">
      <div className="user-details teacher-details">
        <div className="teacher-hero">
          <div className="teacher-avatar">{`${user.first_name?.[0] || ''}${user.last_name?.[0] || ''}`.toUpperCase() || 'AT'}</div>
          <div>
            <h3>{fullName}</h3>
            <a href={`mailto:${user.email}`}>{user.email}</a>
            <div className="teacher-hero-badges">
              <span className={`role-badge role-${user.role}`}>{formatRole(user.role)}</span>
              <span className={`status-badge status-${teacherProfile.status === 'inactive' || !user.is_active ? 'inactive' : 'active'}`}>
                {teacherProfile.status === 'inactive' || !user.is_active ? 'Inactive' : 'Active'}
              </span>
            </div>
          </div>
        </div>

        {isTeacher ? (
          <div className="teacher-detail-tabs" role="tablist">
            {['overview', 'availability', 'workload', 'timetable'].map((tab) => (
              <button
                key={tab}
                type="button"
                className={activeDetailTab === tab ? 'active' : ''}
                onClick={() => setActiveDetailTab(tab)}
              >
                {tab[0].toUpperCase() + tab.slice(1)}
              </button>
            ))}
          </div>
        ) : null}

        {(!isTeacher || activeDetailTab === 'overview') ? (
        <details className="detail-section glass-section" open>
          <summary>Core Profile</summary>
          <div className="detail-grid">
            <div className="detail-item">
              <label>First Name</label>
              {editMode ? (
                <input
                  type="text"
                  name="first_name"
                  value={profileForm.first_name}
                  onChange={handleProfileChange}
                  placeholder="First name"
                />
              ) : (
                <span>{user.first_name}</span>
              )}
            </div>
            <div className="detail-item">
              <label>Last Name</label>
              {editMode ? (
                <input
                  type="text"
                  name="last_name"
                  value={profileForm.last_name}
                  onChange={handleProfileChange}
                  placeholder="Last name"
                />
              ) : (
                <span>{user.last_name}</span>
              )}
            </div>
            <div className="detail-item">
              <label>Gmail</label>
              {editMode ? (
                <input
                  type="email"
                  name="email"
                  value={profileForm.email}
                  onChange={handleProfileChange}
                  placeholder="Email"
                />
              ) : (
                <a href={`mailto:${user.email}`}>{user.email}</a>
              )}
            </div>
            {isTeacher ? (
              <div className="detail-item">
                <label>Department</label>
                <span>{teacherProfile.department || user.department || emptyText}</span>
              </div>
            ) : null}
            <div className="detail-item">
              <label>Role</label>
              {canEditRole ? (
                <div className="role-editor">
                  <select
                    value={newRole}
                    onChange={(e) => setNewRole(e.target.value)}
                  >
                    <option value="teacher">Teacher</option>
                    <option value="admin">Admin</option>
                  </select>
                  {newRole !== user.role && (
                    <button
                      type="button"
                      className="btn-primary btn-small"
                      onClick={handleRoleChange}
                    >
                      Update
                    </button>
                  )}
                </div>
              ) : (
                <span className={`role-badge role-${user.role}`}>
                  {user.role === 'admin' ? 'Administrator' : 'Teacher'}
                </span>
              )}
            </div>
            <div className="detail-item">
              <label>Status</label>
              <span className={`status-badge ${user.is_active ? 'active' : 'inactive'}`}>
                {user.is_active ? 'Active' : 'Inactive'}
              </span>
            </div>
            {canEditProfile && (
              <div className="form-actions profile-actions">
                {editMode ? (
                  <>
                    <button
                      type="button"
                      className="btn-primary"
                      onClick={saveProfile}
                      disabled={isSavingProfile}
                    >
                      {isSavingProfile ? 'Saving...' : 'Save'}
                    </button>
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => {
                        setEditMode(false);
                        setProfileForm({
                          first_name: user.first_name || '',
                          last_name: user.last_name || '',
                          email: user.email || '',
                        });
                        setError('');
                      }}
                    >
                      Cancel
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => setEditMode(true)}
                  >
                    Edit Profile
                  </button>
                )}
              </div>
            )}
            {error && editMode ? (
              <div className="form-error">{error}</div>
            ) : null}
          </div>
        </details>
        ) : null}

        {isTeacher && activeDetailTab === 'overview' ? (
          <>
            <section className="detail-section glass-section">
              <button type="button" className="section-toggle" onClick={() => toggleSection('subjects')}>
                <span>Subject Mapping</span>
                <span>{openSections.subjects ? 'Collapse' : 'Expand'}</span>
              </button>
              {openSections.subjects ? (
                <div className="detail-stack">
                  {mappingMessage ? <div className="page-success" style={{ marginBottom: 8 }}>{mappingMessage}</div> : null}
                  {mappingError ? <div className="form-error" style={{ marginBottom: 8 }}>{mappingError}</div> : null}

                  {editingMapping && isAdmin ? (
                    <div style={{ display: 'grid', gap: 12, padding: 12, background: '#f8fafc', borderRadius: 10, border: '1px solid #e2e8f0' }}>
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Faculty ID
                          <input value={mappingForm.employee_id} onChange={(e) => setMappingForm({ ...mappingForm, employee_id: e.target.value })} />
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Designation
                          <input value={mappingForm.designation} onChange={(e) => setMappingForm({ ...mappingForm, designation: e.target.value })} />
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Phone
                          <input value={mappingForm.phone} onChange={(e) => setMappingForm({ ...mappingForm, phone: e.target.value })} />
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Department
                          <select value={mappingForm.department_id} onChange={(e) => handleMappingDeptChange(e.target.value)}>
                            {departmentsList.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.code})</option>)}
                          </select>
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Max Weekly Hours
                          <input type="number" min="1" max="40" value={mappingForm.weekly_workload} onChange={(e) => setMappingForm({ ...mappingForm, weekly_workload: e.target.value })} />
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Lab Capability
                          <select value={mappingForm.lab_capability ? 'yes' : 'no'} onChange={(e) => setMappingForm({ ...mappingForm, lab_capability: e.target.value === 'yes' })}>
                            <option value="yes">Yes</option>
                            <option value="no">No</option>
                          </select>
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Status
                          <select value={mappingForm.status} onChange={(e) => setMappingForm({ ...mappingForm, status: e.target.value })}>
                            <option value="active">Active</option>
                            <option value="inactive">Inactive</option>
                          </select>
                        </label>
                        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: '0.82rem' }}>
                          Filter Subjects by Semester
                          <select value={mappingSemesterFilter} onChange={(e) => setMappingSemesterFilter(e.target.value)}>
                            <option value="">All Semesters</option>
                            {semestersList.map((s) => <option key={s.id} value={String(s.semester_number)}>{s.name}</option>)}
                          </select>
                        </label>
                      </div>

                      <div>
                        <strong style={{ fontSize: '0.85rem', display: 'block', marginBottom: 6 }}>
                          Assign / Remove Subjects (Department-filtered)
                        </strong>
                        <div style={{ maxHeight: 180, overflowY: 'auto', display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(210px, 1fr))', gap: 6, background: '#fff', padding: 8, borderRadius: 8, border: '1px solid #cbd5e1' }}>
                          {mappingCatalog
                            .filter((subj) => !mappingSemesterFilter || String(subj.code || '').includes(mappingSemesterFilter) || (subj.sections || []).some((sec) => String(sec.name || '').includes(mappingSemesterFilter)))
                            .map((subj) => {
                              const checked = mappingForm.subject_ids.includes(subj.id);
                              const disabled = !mappingForm.lab_capability && subj.requires_lab;
                              return (
                                <label
                                  key={subj.id}
                                  style={{
                                    display: 'flex',
                                    alignItems: 'center',
                                    gap: 6,
                                    fontSize: '0.8rem',
                                    padding: '4px 6px',
                                    borderRadius: 6,
                                    background: checked ? '#eff6ff' : '#f8fafc',
                                    opacity: disabled ? 0.5 : 1,
                                    cursor: disabled ? 'not-allowed' : 'pointer',
                                  }}
                                >
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    disabled={disabled}
                                    onChange={() => toggleMappingSubject(subj)}
                                  />
                                  <span>
                                    <strong>{subj.code}</strong> · {subj.name}{subj.requires_lab ? ' (Lab)' : ''}
                                  </span>
                                </label>
                              );
                            })}
                        </div>
                      </div>

                      <div className="form-actions" style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                        <button type="button" className="btn-secondary" onClick={() => setEditingMapping(false)} disabled={savingMapping}>
                          Cancel
                        </button>
                        <button type="button" className="btn-primary" onClick={saveSubjectMapping} disabled={savingMapping}>
                          {savingMapping ? 'Saving...' : 'Save Changes'}
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="detail-item">
                        <label>Subjects they can teach</label>
                        {renderTags(subjects, (subject) => subject.code ? `${subject.name} (${subject.code})` : subject.name)}
                      </div>
                      <div className="detail-item">
                        <label>Preferred subjects</label>
                        {renderTags(preferredSubjects, (subject) => subject.code ? `${subject.name} (${subject.code})` : subject.name, 'detail-chip preferred')}
                      </div>
                      <div className="detail-item">
                        <label>Semesters they can teach</label>
                        {renderTags(semesters, (semester) => `${semester}${semester === 1 ? 'st' : semester === 2 ? 'nd' : semester === 3 ? 'rd' : 'th'}`, 'semester-badge')}
                      </div>
                      <div className="detail-grid">
                        <div className="detail-item">
                          <label>Lab Capability</label>
                          <span>{teacherProfile.lab_capability ? 'Yes' : 'No'}</span>
                        </div>
                        <div className="detail-item">
                          <label>Theory Capability</label>
                          <span>{teacherProfile.theory_capability ? 'Yes' : 'No'}</span>
                        </div>
                      </div>
                      {isAdmin ? (
                        <div className="form-actions" style={{ marginTop: 8 }}>
                          <button type="button" className="btn-primary btn-small" onClick={openSubjectMappingEditor}>
                            Edit Subject Mapping &amp; Faculty
                          </button>
                        </div>
                      ) : null}
                    </>
                  )}
                </div>
              ) : null}
            </section>

            <section className="detail-section glass-section">
              <button type="button" className="section-toggle" onClick={() => toggleSection('availability')}>
                <span>Availability Configuration</span>
                <span>{openSections.availability ? 'Collapse' : 'Expand'}</span>
              </button>
              {openSections.availability ? (
                <div className="detail-stack">
                  {canEditPreferences ? (
                    <div className="availability-form-grid">
                      <label className="detail-item">
                        <span>Available Time</span>
                        <input name="available_time" value={availabilityForm.available_time} onChange={handleAvailabilityChange} placeholder="09:00-17:00" />
                      </label>
                      <label className="detail-item">
                        <span>Preferred Slots</span>
                        <input name="preferred_slots" value={availabilityForm.preferred_slots} onChange={handleAvailabilityChange} placeholder="09:00, 10:00" />
                      </label>
                      <label className="detail-item">
                        <span>Morning / Evening</span>
                        <select name="preference" value={availabilityForm.preference} onChange={handleAvailabilityChange}>
                          <option value="morning">Morning</option>
                          <option value="evening">Evening</option>
                          <option value="none">No preference</option>
                        </select>
                      </label>
                      <label className="detail-item">
                        <span>Max Classes Per Day</span>
                        <input name="max_classes_per_day" type="number" min="1" max="8" value={availabilityForm.max_classes_per_day} onChange={handleAvailabilityChange} />
                      </label>
                      <label className="checkbox-row">
                        <input name="lab_preference" type="checkbox" checked={availabilityForm.lab_preference} onChange={handleAvailabilityChange} />
                        Lab preference
                      </label>
                      <div className="detail-item full-span">
                        <span>Available Days</span>
                        <div className="day-toggle-row">
                          {['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'].map((day) => (
                            <button key={day} type="button" className={availabilityForm.available_days.includes(day) ? 'active' : ''} onClick={() => toggleAvailableDay(day)}>
                              {day.slice(0, 3)}
                            </button>
                          ))}
                        </div>
                      </div>
                      <label className="detail-item full-span">
                        <span>Unavailable Slots</span>
                        <textarea name="unavailable_slots" rows={4} value={availabilityForm.unavailable_slots} onChange={handleAvailabilityChange} placeholder="Monday 14:00-15:00 Meeting" />
                      </label>
                    </div>
                  ) : (
                    <div className="detail-grid">
                      <div className="detail-item">
                        <label>Available Time</label>
                        <span>{teacherProfile.available_time || emptyText}</span>
                      </div>
                      <div className="detail-item">
                        <label>Max Classes Per Day</label>
                        <span>{teacherProfile.max_classes_per_day || emptyText}</span>
                      </div>
                      <div className="detail-item">
                        <label>Slot Preference</label>
                        <span>{teacherProfile.prefers_morning ? 'Morning' : teacherProfile.prefers_evening ? 'Evening' : emptyText}</span>
                      </div>
                      <div className="detail-item">
                        <label>Lab Preference</label>
                        <span>{teacherProfile.lab_preference ? 'Yes' : 'No'}</span>
                      </div>
                    </div>
                  )}
                  {!canEditPreferences && (
                    <>
                      <div className="detail-item">
                        <label>Available Days</label>
                        {renderTags(availableDays, (day) => day, 'availability-chip')}
                      </div>
                      <div className="detail-item">
                        <label>Unavailable Slots</label>
                        {unavailableSlots.length ? (
                          <div className="chip-cloud">
                            {unavailableSlots.map((slot) => (
                              <span key={slot.id} className="availability-chip unavailable">
                                {slot.day_of_week} {slot.start_time}-{slot.end_time}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="muted-text">No blocked slots configured</span>
                        )}
                      </div>
                    </>
                  )}
                </div>
              ) : null}
            </section>

            <section className="detail-section glass-section">
              <button type="button" className="section-toggle" onClick={() => toggleSection('workload')}>
                <span>Workload & Sections</span>
                <span>{openSections.workload ? 'Collapse' : 'Expand'}</span>
              </button>
              {openSections.workload ? (
                <div className="detail-grid">
                  <div className="detail-item">
                    <label>Expected weekly hours</label>
                    <span>{formatHours(teacherWorkload?.expected_hours_per_week ?? teacherProfile.weekly_workload)}</span>
                  </div>
                  <div className="detail-item">
                    <label>Actual assigned hours</label>
                    <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.actual_hours_per_week)}</span>
                  </div>
                  <div className="detail-item">
                    <label>Workload status</label>
                    <span className={`report-status ${workloadStatusClass(teacherWorkload?.workload_status)}`}>
                      {teacherWorkloadLoading ? 'Loading…' : teacherWorkload?.workload_status || 'Cannot Determine'}
                    </span>
                  </div>
                  <div className="detail-item">
                    <label>Remaining workload hours</label>
                    <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.remaining_workload_hours)}</span>
                  </div>
                  <div className="detail-item">
                    <label>Assigned Sections</label>
                    {renderTags(assignedSections, (section) => section)}
                  </div>
                  {canEditPreferences && (
                    <div className="form-actions">
                      <button
                        type="button"
                        className="btn-primary"
                        onClick={saveAvailability}
                        disabled={isSavingAvailability}
                      >
                        {isSavingAvailability ? 'Saving...' : 'Save Availability'}
                      </button>
                    </div>
                  )}
                </div>
              ) : null}
            </section>
          </>
        ) : null}

        {isTeacher && activeDetailTab === 'availability' ? (
          <section className="detail-section glass-section">
            <div className="section-toggle static-heading">
              <span>Availability Preferences</span>
              <span>{canEditPreferences ? 'Editable' : 'Read only'}</span>
            </div>
            <div className="availability-form-grid">
              <label className="detail-item">
                <span>Available Time</span>
                <input name="available_time" value={availabilityForm.available_time} onChange={handleAvailabilityChange} disabled={!canEditPreferences} placeholder="09:00-17:00" />
              </label>
              <label className="detail-item">
                <span>Preferred Slots</span>
                <input name="preferred_slots" value={availabilityForm.preferred_slots} onChange={handleAvailabilityChange} disabled={!canEditPreferences} placeholder="09:00, 10:00" />
              </label>
              <label className="detail-item">
                <span>Morning / Evening</span>
                <select name="preference" value={availabilityForm.preference} onChange={handleAvailabilityChange} disabled={!canEditPreferences}>
                  <option value="morning">Morning</option>
                  <option value="evening">Evening</option>
                  <option value="none">No preference</option>
                </select>
              </label>
              <label className="detail-item">
                <span>Max Classes Per Day</span>
                <input name="max_classes_per_day" type="number" min="1" max="8" value={availabilityForm.max_classes_per_day} onChange={handleAvailabilityChange} disabled={!canEditPreferences} />
              </label>
              <div className="detail-item full-span">
                <span>Available Days</span>
                <div className="day-toggle-row">
                  {weekDays.map((day) => (
                    <button key={day} type="button" className={availabilityForm.available_days.includes(day) ? 'active' : ''} onClick={() => toggleAvailableDay(day)} disabled={!canEditPreferences}>
                      {day.slice(0, 3)}
                    </button>
                  ))}
                </div>
              </div>
              <label className="checkbox-row">
                <input name="lab_preference" type="checkbox" checked={availabilityForm.lab_preference} onChange={handleAvailabilityChange} disabled={!canEditPreferences} />
                Lab preference
              </label>
              <label className="detail-item full-span">
                <span>Unavailable Slots</span>
                <textarea name="unavailable_slots" rows={4} value={availabilityForm.unavailable_slots} onChange={handleAvailabilityChange} disabled={!canEditPreferences} placeholder="Monday 14:00-15:00 Meeting" />
              </label>
            </div>
            {canEditPreferences ? (
              <div className="action-buttons">
                <button type="button" className="btn-primary" onClick={saveAvailability} disabled={isSavingAvailability}>
                  {isSavingAvailability ? 'Saving...' : 'Save Preferences'}
                </button>
              </div>
            ) : null}
          </section>
        ) : null}

        {isTeacher && activeDetailTab === 'workload' ? (
          <section className="detail-section glass-section">
            <div className="detail-grid">
              <div className="detail-item">
                <label>Expected weekly hours</label>
                <span>{formatHours(teacherWorkload?.expected_hours_per_week ?? teacherProfile.weekly_workload)}</span>
              </div>
              <div className="detail-item">
                <label>Actual assigned hours</label>
                <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.actual_hours_per_week)}</span>
              </div>
              <div className="detail-item">
                <label>Theory hours</label>
                <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.theory_hours)}</span>
              </div>
              <div className="detail-item">
                <label>Lab hours</label>
                <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.lab_hours)}</span>
              </div>
              <div className="detail-item">
                <label>Project hours</label>
                <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.project_hours)}</span>
              </div>
              <div className="detail-item">
                <label>Remaining workload hours</label>
                <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.remaining_workload_hours)}</span>
              </div>
              <div className="detail-item">
                <label>Excess workload hours</label>
                <span>{teacherWorkloadLoading ? 'Loading…' : formatHours(teacherWorkload?.excess_workload_hours)}</span>
              </div>
              <div className="detail-item">
                <label>Workload status</label>
                <span className={`report-status ${workloadStatusClass(teacherWorkload?.workload_status)}`}>
                  {teacherWorkloadLoading ? 'Loading…' : teacherWorkload?.workload_status || 'Cannot Determine'}
                </span>
              </div>
              <div className="detail-item">
                <label>Assigned Sections</label>
                {renderTags(assignedSections, (section) => section)}
              </div>
            </div>
          </section>
        ) : null}

        {isTeacher && activeDetailTab === 'timetable' ? (
          <section className="detail-section glass-section">
            <p className="muted-text">Use View Timetable on the Teacher Timetables page for the expandable weekly schedule.</p>
          </section>
        ) : null}

        {(!isTeacher || activeDetailTab === 'overview') ? (
        <section className="detail-section glass-section">
          <button type="button" className="section-toggle" onClick={() => toggleSection('admin')}>
            <span>Account Controls</span>
            <span>{openSections.admin ? 'Collapse' : 'Expand'}</span>
          </button>
          {openSections.admin ? (
          <>
          <div className="detail-grid">
            <div className="detail-item">
              <label>Password Reset Required</label>
              <span className={`status-badge ${user.must_change_password ? 'warning' : 'success'}`}>
                {user.must_change_password ? 'Yes' : 'No'}
              </span>
            </div>
            {user.created_at && (
              <div className="detail-item">
                <label>Account Created</label>
                <span>{new Date(user.created_at).toLocaleDateString()}</span>
              </div>
            )}
            {user.last_login && (
              <div className="detail-item">
                <label>Last Login</label>
                <span>{new Date(user.last_login).toLocaleDateString()}</span>
              </div>
            )}
          </div>

        {(canResetPassword || canDelete) && (
            <div className="action-buttons">
              {canResetPassword && (
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={handleResetPassword}
                  disabled={isResetting}
                >
                  {isResetting ? 'Resetting...' : 'Reset Password'}
                </button>
              )}
              {canDelete && (
                <button
                  type="button"
                  className="btn-danger"
                  onClick={handleDelete}
                  disabled={isDeleting}
                >
                  {isDeleting ? 'Deleting...' : 'Delete User'}
                </button>
              )}
            </div>
        )}
          </>
          ) : null}
        </section>
        ) : null}
      </div>
    </Modal>
  );
};

export default UserDetailsModal;

/**
 * CebApp Center ERP - Shared Fetch + CSRF + Toast Utility
 * Replaces legacy jQuery AJAX & SweetAlert boilerplate cleanly with Fetch + Alpine events.
 */
window.CebApp = {
  getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  },

  toast(message, type = 'success') {
    window.dispatchEvent(new CustomEvent('erp-toast', { detail: { message, type } }));
  },

  async request(url, { method = 'POST', body = null, isFormData = false } = {}) {
    const headers = {
      'X-CSRFToken': this.getCsrfToken(),
      'X-Requested-With': 'XMLHttpRequest',
    };
    let payload = body;
    if (body && !isFormData) {
      headers['Content-Type'] = 'application/json';
      payload = JSON.stringify(body);
    }

    const response = await fetch(url, {
      method,
      headers,
      body: payload,
      credentials: 'same-origin',
    });

    const contentType = response.headers.get('content-type') || '';
    const data = contentType.includes('application/json')
      ? await response.json()
      : { success: response.ok, message: response.ok ? 'Done' : `Request failed (${response.status})` };

    if (!response.ok || data.success === false) {
      throw new Error(data.message || data.error || `Request failed (${response.status})`);
    }
    return data;
  },

  formatPHP(value) {
    const num = Number(value || 0);
    return '₱' + num.toLocaleString('en-PH', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  },
};

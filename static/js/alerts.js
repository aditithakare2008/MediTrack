// alerts.js – Handles browser notification permission and polling for new caregiver alerts
// Light‑theme only, no external dependencies.

(function () {
  const enableBtn = document.getElementById('enable-notifs');
  if (!enableBtn) return;

  // Helper: show a temporary toast/message (optional)
  function showInfo(message) {
    // Simple Bootstrap toast could be added; for now use console.info()
    console.info('[MediTrack] ' + message);
  }

  // Request permission when user clicks the button
  enableBtn.addEventListener('click', function () {
    if (!('Notification' in window)) {
      alert('This browser does not support desktop notifications.');
      return;
    }
    // Only request if not granted or denied previously
    if (Notification.permission === 'default') {
      Notification.requestPermission().then(function (perm) {
        if (perm === 'granted') {
          alert('Browser notifications enabled. You will receive alerts here.');
          startPolling();
        } else if (perm === 'denied') {
          alert('Notifications denied. You can enable them in browser settings later.');
        }
      });
    } else if (Notification.permission === 'granted') {
      alert('Notifications already enabled.');
      startPolling();
    } else {
      alert('Notifications have been denied. Please change browser settings to allow them.');
    }
  });

  // Polling interval (ms) – 20 seconds by default
  const POLL_INTERVAL = 20000;
  let pollTimer = null;

  function startPolling() {
    if (pollTimer) return; // already running
    fetchAlerts();
    pollTimer = setInterval(fetchAlerts, POLL_INTERVAL);
  }

  function fetchAlerts() {
    fetch('/caregiver/alerts/poll')
      .then(function (resp) {
        if (!resp.ok) throw new Error('Network response was not ok');
        return resp.json();
      })
      .then(function (data) {
        if (!data.alerts || !Array.isArray(data.alerts)) return;
        const seen = JSON.parse(localStorage.getItem('meditrackSeenAlerts') || '[]');
        const newSeen = new Set(seen);
        data.alerts.forEach(function (alert) {
          if (newSeen.has(alert.id)) return; // already shown
          showNotification(alert);
          newSeen.add(alert.id);
        });
        localStorage.setItem('meditrackSeenAlerts', JSON.stringify(Array.from(newSeen)));
      })
      .catch(function (err) {
        console.error('Alert polling error:', err);
        // Silently ignore – next poll will retry
      });
  }

  function showNotification(alert) {
    const titleMap = {
      PROACTIVE_RISK: 'MediTrack — Patient Attention',
      MISSED_DOSE: 'MediTrack — Missed‑Response Alert'
    };
    const bodyMap = {
      PROACTIVE_RISK: 'A linked patient has a high predicted risk of missing an upcoming medicine reminder. Open MediTrack to review.',
      MISSED_DOSE: 'A linked patient has not responded to a scheduled medicine reminder within the configured response window. Open MediTrack to review.'
    };
    const title = titleMap[alert.type] || 'MediTrack — Alert';
    const body = bodyMap[alert.type] || alert.message;
    const notification = new Notification(title, {
      body: body,
      tag: String(alert.id), // avoid duplicate OS notifications
      data: { url: alert.link }
    });
    notification.onclick = function (event) {
      event.preventDefault();
      const url = event.target.data.url;
      if (url) {
        window.open(url, '_blank');
      }
    };
  }
})();

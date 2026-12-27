// reminder_poll.js — Centralized Patient Reminder Preferences & Polling
// - Independent Sound Notifications (Web Audio API chime; no missing mp3 dependency)
// - Independent Voice Reminders (Web Speech API)
// - Persistent DB-backed preferences synced via POST /patient/preferences
// - Honest client-side delivery status logging via POST /patient/reminders/delivery-status
// - Singleton guard prevents duplicate timers or event listeners

(function () {
  if (window.__meditrackReminderPollInitialized) {
    return;
  }
  window.__meditrackReminderPollInitialized = true;

  const POLL_INTERVAL_MS = 20000;
  const ANNOUNCED_KEY = 'meditrack_announced_reminders';
  const SOUND_ENABLED_KEY = 'meditrack_sound_enabled';
  const VOICE_ENABLED_KEY = 'meditrack_voice_enabled';

  let audioCtx = null;
  let pollTimer = null;
  let isPlayingAlarm = false;
  let activeOscillators = [];

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  function persistPreference(payload) {
    fetch('/patient/preferences', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': getCsrfToken()
      },
      body: JSON.stringify(payload)
    }).catch(function () {
      // Keep local state even if offline; next toggle will sync
    });
  }

  function reportDeliveryStatus(eventId, status, errorMsg) {
    fetch('/patient/reminders/delivery-status', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': getCsrfToken()
      },
      body: JSON.stringify({
        event_id: eventId,
        status: status,
        error: errorMsg || null
      })
    }).catch(function () {
      // Do not break reminder flow if telemetry fails
    });
  }

  // ----- Storage helpers -----
  function isSoundEnabled() {
    return localStorage.getItem(SOUND_ENABLED_KEY) === 'true';
  }

  function isVoiceEnabled() {
    return localStorage.getItem(VOICE_ENABLED_KEY) === 'true';
  }

  function getAnnouncedMap() {
    try {
      const raw = localStorage.getItem(ANNOUNCED_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch (e) {
      return {};
    }
  }

  function setAnnouncedMap(map) {
    try {
      localStorage.setItem(ANNOUNCED_KEY, JSON.stringify(map));
    } catch (e) {
      // Ignore storage quota errors
    }
  }

  function shouldAnnounce(reminder, map) {
    return map[reminder.id] !== reminder.next_reminder_iso;
  }

  // ----- Inline status feedback -----
  function showStatus(message, variant) {
    const statusEl = document.getElementById('reminder-settings-status');
    if (!statusEl) return;
    const tone = variant || 'info';
    statusEl.className = `alert alert-${tone} py-2 px-3 small mb-0 mt-3`;
    statusEl.textContent = message;
    statusEl.classList.remove('d-none');
  }

  function updateToggleBadge(badgeId, enabled) {
    const badge = document.getElementById(badgeId);
    if (!badge) return;
    if (enabled) {
      badge.textContent = 'ON';
      badge.className = 'badge rounded-pill bg-success-subtle text-success border border-success-subtle px-2 py-1';
    } else {
      badge.textContent = 'OFF';
      badge.className = 'badge rounded-pill bg-light text-secondary border px-2 py-1';
    }
  }

  // ----- Web Audio API synthesized chime -----
  function getAudioContext() {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) {
      return null;
    }
    if (!audioCtx || audioCtx.state === 'closed') {
      audioCtx = new AudioContextClass();
    }
    return audioCtx;
  }

  function stopReminderSound() {
    activeOscillators.forEach(function (osc) {
      try {
        osc.stop();
        osc.disconnect();
      } catch (e) {
        // Already stopped
      }
    });
    activeOscillators = [];
    isPlayingAlarm = false;
  }

  function playReminderChime() {
    const ctx = getAudioContext();
    if (!ctx) {
      return Promise.reject(new Error('Web Audio API is not supported in this browser.'));
    }

    const startPlayback = function () {
      if (isPlayingAlarm) {
        return true;
      }
      isPlayingAlarm = true;
      const now = ctx.currentTime;
      const notes = [
        { freq: 523.25, start: 0.0, duration: 0.22 },
        { freq: 659.25, start: 0.24, duration: 0.22 },
        { freq: 783.99, start: 0.48, duration: 0.36 }
      ];

      notes.forEach(function (note) {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(note.freq, now + note.start);

        gain.gain.setValueAtTime(0.0001, now + note.start);
        gain.gain.exponentialRampToValueAtTime(0.32, now + note.start + 0.03);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + note.start + note.duration);

        osc.connect(gain);
        gain.connect(ctx.destination);

        osc.start(now + note.start);
        osc.stop(now + note.start + note.duration + 0.02);
        activeOscillators.push(osc);

        osc.onended = function () {
          activeOscillators = activeOscillators.filter(function (o) {
            return o !== osc;
          });
          if (activeOscillators.length === 0) {
            isPlayingAlarm = false;
          }
        };
      });
      return true;
    };

    if (ctx.state === 'suspended') {
      return ctx.resume().then(startPlayback);
    }
    return Promise.resolve(startPlayback());
  }

  // ----- Web Speech API voice reminder -----
  function speakText(text) {
    if (!('speechSynthesis' in window)) {
      return false;
    }
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = 'en-US';
      utter.rate = 0.95;
      utter.volume = 1.0;

      const assignVoiceAndSpeak = function () {
        const voices = window.speechSynthesis.getVoices();
        const enVoice = voices.find(function (v) {
          return v.lang && v.lang.toLowerCase().startsWith('en');
        });
        if (enVoice) {
          utter.voice = enVoice;
        }
        window.speechSynthesis.speak(utter);
      };

      if (window.speechSynthesis.getVoices().length > 0) {
        assignVoiceAndSpeak();
      } else {
        window.speechSynthesis.addEventListener('voiceschanged', assignVoiceAndSpeak, { once: true });
        setTimeout(function () {
          if (!window.speechSynthesis.speaking && !window.speechSynthesis.pending) {
            window.speechSynthesis.speak(utter);
          }
        }, 250);
      }
      return true;
    } catch (e) {
      return false;
    }
  }

  // ----- In-page reminder toast banner -----
  function showInPageReminder(reminder) {
    const container = document.getElementById('live-reminder-toast-container');
    if (!container) return;

    const existing = document.getElementById('reminder-toast-' + reminder.id);
    if (existing) existing.remove();

    const alertDiv = document.createElement('div');
    alertDiv.id = 'reminder-toast-' + reminder.id;
    alertDiv.className = 'alert alert-primary shadow-sm border-primary-subtle d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3';
    alertDiv.setAttribute('role', 'alert');

    const textWrap = document.createElement('div');
    textWrap.className = 'd-flex align-items-center gap-2';
    const icon = document.createElement('i');
    icon.className = 'bi bi-alarm-fill text-primary fs-5';
    const msg = document.createElement('span');
    msg.innerHTML = '<strong>Dose Due:</strong> ';
    const detail = document.createTextNode(
      reminder.medicine_name + ' (' + reminder.dosage + ') — scheduled at ' + reminder.scheduled_time
    );
    msg.appendChild(detail);
    textWrap.appendChild(icon);
    textWrap.appendChild(msg);

    const actionsWrap = document.createElement('div');
    actionsWrap.className = 'd-flex align-items-center gap-2';
    const viewLink = document.createElement('a');
    viewLink.href = '/patient/reminders';
    viewLink.className = 'btn btn-sm btn-primary-meditrack rounded-pill px-3';
    viewLink.textContent = 'View Reminder';

    const dismissBtn = document.createElement('button');
    dismissBtn.type = 'button';
    dismissBtn.className = 'btn btn-sm btn-outline-secondary rounded-pill px-2';
    dismissBtn.textContent = 'Dismiss';
    dismissBtn.addEventListener('click', function () {
      stopReminderSound();
      if ('speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
      alertDiv.remove();
    });

    actionsWrap.appendChild(viewLink);
    actionsWrap.appendChild(dismissBtn);
    alertDiv.appendChild(textWrap);
    alertDiv.appendChild(actionsWrap);
    container.appendChild(alertDiv);
  }

  // ----- Optional browser notification -----
  function showBrowserNotification(title, body) {
    if (!('Notification' in window) || Notification.permission !== 'granted') return false;
    try {
      const notif = new Notification(title, { body: body });
      notif.onclick = function () {
        window.focus();
        window.location.href = '/patient/reminders';
      };
      return true;
    } catch (e) {
      return false;
    }
  }

  // ----- Core polling loop -----
  function scheduleNextPoll() {
    if (pollTimer) {
      clearTimeout(pollTimer);
    }
    pollTimer = setTimeout(pollReminders, POLL_INTERVAL_MS);
  }

  function pollReminders() {
    fetch('/patient/reminders/poll', { credentials: 'same-origin' })
      .then(function (resp) {
        if (!resp.ok) throw new Error('Polling failed with status ' + resp.status);
        return resp.json();
      })
      .then(function (reminders) {
        if (!Array.isArray(reminders)) return;
        const announcedMap = getAnnouncedMap();
        let changed = false;
        let soundPlayedThisPoll = false;

        reminders.forEach(function (rem) {
          if (!shouldAnnounce(rem, announcedMap)) {
            return;
          }

          showInPageReminder(rem);
          const notifRequested = showBrowserNotification(
            'MediTrack — Dose Due',
            rem.medicine_name + ' (' + rem.dosage + ') is due now.'
          );
          if (notifRequested) {
            reportDeliveryStatus(rem.id, 'BROWSER_NOTIFIED');
          }

          if (isSoundEnabled() && !soundPlayedThisPoll) {
            soundPlayedThisPoll = true;
            playReminderChime()
              .then(function () {
                reportDeliveryStatus(rem.id, 'AUDIO_ATTEMPTED');
              })
              .catch(function (err) {
                reportDeliveryStatus(rem.id, 'FAILED', err ? err.message : 'Autoplay blocked');
                showStatus(
                  'Browser blocked automatic alarm sound. Click "Test Sound" inside Reminder Preferences to allow audio.',
                  'warning'
                );
              });
          }

          if (isVoiceEnabled()) {
            const phrase =
              'Reminder: it is time to take ' + rem.medicine_name + ', ' + rem.dosage + '.';
            const ok = speakText(phrase);
            if (!ok) {
              reportDeliveryStatus(rem.id, 'FAILED', 'Speech synthesis unavailable');
            }
          }

          announcedMap[rem.id] = rem.next_reminder_iso;
          changed = true;
        });

        if (changed) {
          setAnnouncedMap(announcedMap);
        }
      })
      .catch(function (err) {
        console.warn('MediTrack reminder poll skipped:', err.message);
      })
      .finally(scheduleNextPoll);
  }

  // ----- Bind centralized Reminder Preferences controls -----
  document.addEventListener('DOMContentLoaded', function () {
    const settingsSection = document.getElementById('reminder-settings');
    if (settingsSection) {
      if (settingsSection.dataset.soundEnabled === 'true' || settingsSection.dataset.soundEnabled === 'false') {
        localStorage.setItem(SOUND_ENABLED_KEY, settingsSection.dataset.soundEnabled);
      }
      if (settingsSection.dataset.voiceEnabled === 'true' || settingsSection.dataset.voiceEnabled === 'false') {
        localStorage.setItem(VOICE_ENABLED_KEY, settingsSection.dataset.voiceEnabled);
      }
    }

    if (localStorage.getItem(SOUND_ENABLED_KEY) === null) {
      localStorage.setItem(SOUND_ENABLED_KEY, 'false');
    }
    if (localStorage.getItem(VOICE_ENABLED_KEY) === null) {
      localStorage.setItem(VOICE_ENABLED_KEY, 'false');
    }

    const soundToggle = document.getElementById('sound-toggle');
    const voiceToggle = document.getElementById('voice-toggle');
    const testSoundBtn = document.getElementById('test-sound-btn');
    const testVoiceBtn = document.getElementById('test-voice-btn');

    if (soundToggle) {
      const enabled = isSoundEnabled();
      soundToggle.checked = enabled;
      updateToggleBadge('sound-status-badge', enabled);

      soundToggle.addEventListener('change', function () {
        const nextState = soundToggle.checked;
        localStorage.setItem(SOUND_ENABLED_KEY, nextState ? 'true' : 'false');
        updateToggleBadge('sound-status-badge', nextState);
        persistPreference({ sound_enabled: nextState });

        if (nextState) {
          playReminderChime()
            .then(function () {
              showStatus('Sound notifications saved ON. A chime will play when a dose becomes due (browser permitting).', 'success');
            })
            .catch(function () {
              showStatus(
                'Sound preference saved ON. Click "Test Sound" if your browser requires audio permission.',
                'warning'
              );
            });
        } else {
          stopReminderSound();
          showStatus('Sound notifications saved OFF. Visual reminders and dose tracking remain active.', 'secondary');
        }
      });
    }

    if (voiceToggle) {
      const enabled = isVoiceEnabled();
      const speechSupported = 'speechSynthesis' in window;
      voiceToggle.checked = enabled && speechSupported;
      voiceToggle.disabled = !speechSupported;
      updateToggleBadge('voice-status-badge', voiceToggle.checked);

      if (!speechSupported) {
        if (testVoiceBtn) testVoiceBtn.disabled = true;
        showStatus('Voice reminders are not supported in this browser.', 'warning');
      }

      voiceToggle.addEventListener('change', function () {
        if (!('speechSynthesis' in window)) {
          voiceToggle.checked = false;
          updateToggleBadge('voice-status-badge', false);
          showStatus('Voice reminders are not supported in this browser.', 'warning');
          return;
        }
        const nextState = voiceToggle.checked;
        localStorage.setItem(VOICE_ENABLED_KEY, nextState ? 'true' : 'false');
        updateToggleBadge('voice-status-badge', nextState);
        persistPreference({ voice_enabled: nextState });

        if (nextState) {
          try {
            const unlock = new SpeechSynthesisUtterance('');
            window.speechSynthesis.speak(unlock);
          } catch (e) {
            // Ignore unlock failure
          }
          showStatus('Voice reminders saved ON. Due medicines will be announced aloud when this page is open.', 'success');
        } else {
          window.speechSynthesis.cancel();
          showStatus('Voice reminders saved OFF. Sound and visual reminders remain independent.', 'secondary');
        }
      });
    }

    if (testSoundBtn) {
      testSoundBtn.addEventListener('click', function () {
        playReminderChime()
          .then(function () {
            showStatus('Test alarm chime attempted. Confirm that you heard the 3-note tone on your speakers.', 'success');
          })
          .catch(function (err) {
            showStatus('Unable to play sound: ' + (err.message || 'audio blocked by browser.'), 'danger');
          });
      });
    }

    if (testVoiceBtn) {
      testVoiceBtn.addEventListener('click', function () {
        if (!('speechSynthesis' in window)) {
          showStatus('Your browser does not support speech synthesis.', 'warning');
          return;
        }
        const ok = speakText("Hello! This is a test voice reminder from MediTrack. It's time to take your medicine.");
        if (ok) {
          showStatus('Test voice reminder requested. Confirm you heard the spoken message.', 'info');
        } else {
          showStatus('Unable to start voice reminder playback in this browser.', 'danger');
        }
      });
    }

    pollReminders();
  });

  window.addEventListener('beforeunload', function () {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    stopReminderSound();
  });
})();

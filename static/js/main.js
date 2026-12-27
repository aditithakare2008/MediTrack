// MediTrack Client-Side Utilities

document.addEventListener('DOMContentLoaded', function () {
  // Auto-dismiss alert banners after 5 seconds
  const autoAlerts = document.querySelectorAll('.alert-dismissible');
  autoAlerts.forEach(function (alert) {
    setTimeout(function () {
      try {
        const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
        bsAlert.close();
      } catch (e) {
        // Fallback
        alert.style.display = 'none';
      }
    }, 5000);
  });
});

/**
 * Renders an adherence doughnut chart
 * @param {string} canvasId
 * @param {number} taken
 * @param {number} skipped
 * @param {number} missed
 */
function renderAdherenceDoughnut(canvasId, taken, skipped, missed) {
  const ctx = document.getElementById(canvasId);
  if (!ctx) return;

  const total = taken + skipped + missed;

  if (total === 0) {
    new Chart(ctx, {
      type: 'doughnut',
      data: {
        labels: ['No Recorded Past Doses'],
        datasets: [
          {
            data: [1],
            backgroundColor: ['#e2e8f0'],
            borderColor: ['#ffffff'],
            borderWidth: 2,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            position: 'bottom',
            labels: {
              font: { size: 12, weight: '500' },
              boxWidth: 14,
              padding: 15,
            },
          },
          tooltip: {
            callbacks: {
              label: function () {
                return ' No past scheduled doses recorded yet';
              },
            },
          },
        },
        cutout: '72%',
      },
    });
    return;
  }

  const takenPct = Math.round((taken / total) * 100);

  new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels: ['Taken', 'Skipped', 'Missed'],
      datasets: [
        {
          data: [taken, skipped, missed],
          backgroundColor: ['#059669', '#d97706', '#dc2626'],
          borderColor: ['#ffffff', '#ffffff', '#ffffff'],
          borderWidth: 2,
          hoverOffset: 4,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: 'bottom',
          labels: {
            font: { size: 12, weight: '500' },
            boxWidth: 14,
            padding: 15,
          },
        },
        tooltip: {
          callbacks: {
            label: function (context) {
              const val = context.raw || 0;
              const pct = total > 0 ? Math.round((val / total) * 100) : 0;
              return ` ${context.label}: ${val} doses (${pct}%)`;
            },
          },
        },
      },
      cutout: '72%',
    },
  });
}

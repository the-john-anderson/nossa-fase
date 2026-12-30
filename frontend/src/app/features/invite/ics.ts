import { type EventInfo } from '../../core/api/models';

const TITLE = 'Casamento John & Laila — Nossa Fase';

/**
 * Converte data (`YYYY-MM-DD`) e horário (`HH:MM`) em UTC para `YYYYMMDDTHHMMSSZ`,
 * considerando o fuso de Brasília (`America/Sao_Paulo`, UTC-3 sem horário de verão).
 */
function toUtcStamp(eventDate: string, time: string): string {
  const [year = 2027, month = 5, day = 29] = eventDate.split('-').map(Number);
  const [hour = 15, minute = 0] = time.split(':').map(Number);
  const utc = new Date(Date.UTC(year, month - 1, day, hour + 3, minute, 0));
  const pad = (value: number): string => String(value).padStart(2, '0');
  return (
    `${utc.getUTCFullYear()}${pad(utc.getUTCMonth() + 1)}${pad(utc.getUTCDate())}` +
    `T${pad(utc.getUTCHours())}${pad(utc.getUTCMinutes())}00Z`
  );
}

function escapeIcsText(value: string): string {
  return value
    .replaceAll('\\', '\\\\')
    .replaceAll(';', '\\;')
    .replaceAll(',', '\\,')
    .replaceAll('\n', '\\n');
}

export function googleCalendarUrl(info: EventInfo): string {
  const dates = `${toUtcStamp(info.event_date, info.start_time)}/${toUtcStamp(info.event_date, info.end_time)}`;
  const details = `Casamento de John & Laila no ${info.venue_name}. Traje: ${info.dress_code.style}.`;
  const params = new URLSearchParams({
    action: 'TEMPLATE',
    text: TITLE,
    dates,
    location: `${info.venue_name} — ${info.address}`,
    details,
  });
  return `https://calendar.google.com/calendar/render?${params.toString()}`;
}

export function buildIcsContent(info: EventInfo): string {
  const start = toUtcStamp(info.event_date, info.start_time);
  const end = toUtcStamp(info.event_date, info.end_time);
  const location = escapeIcsText(`${info.venue_name} — ${info.address}`);
  const description = escapeIcsText(
    `Casamento de John & Laila no ${info.venue_name}. Traje: ${info.dress_code.style}.`,
  );
  return [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//Nossa Fase//Convite Casamento//PT-BR',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    'BEGIN:VEVENT',
    `UID:casamento-john-laila-${info.event_date}@nossafase.live`,
    `DTSTAMP:${start}`,
    `DTSTART:${start}`,
    `DTEND:${end}`,
    `SUMMARY:${escapeIcsText(TITLE)}`,
    `LOCATION:${location}`,
    `DESCRIPTION:${description}`,
    'END:VEVENT',
    'END:VCALENDAR',
    '',
  ].join('\r\n');
}

export function formatEventDate(isoDate: string): string {
  const [year = 2027, month = 5, day = 29] = isoDate.split('-').map(Number);
  const date = new Date(Date.UTC(year, month - 1, day, 12, 0, 0));
  return new Intl.DateTimeFormat('pt-BR', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(date);
}

import { Pipe, type PipeTransform } from '@angular/core';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

const relative = new Intl.RelativeTimeFormat('pt-BR', { numeric: 'auto' });
const absolute = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'long', timeStyle: 'short' });
const day = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short' });
const compact = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' });

/** "há 5 minutos", "ontem", "há 2 semanas". Relógio adiantado do servidor vira "agora mesmo". */
export function relativeDate(iso: string, now = Date.now()): string {
  const elapsed = now - Date.parse(iso);
  if (elapsed < MINUTE) {
    return 'agora mesmo';
  }
  if (elapsed < HOUR) {
    return relative.format(-Math.floor(elapsed / MINUTE), 'minute');
  }
  const days = calendarDays(iso, now);
  if (days === 0) {
    return relative.format(-Math.floor(elapsed / HOUR), 'hour');
  }
  if (days < 7) {
    return relative.format(-days, 'day');
  }
  if (days < 30) {
    return relative.format(-Math.floor(days / 7), 'week');
  }
  if (days < 365) {
    return relative.format(-Math.floor(days / 30.44), 'month');
  }
  return relative.format(-Math.floor(days / 365), 'year');
}

/** O prazo que os Termos de Uso prometem para responder a um pedido de devolução. */
const ANSWER_DAYS = 15;

/** "16/01/2027": até quando o casal responde ao pedido de devolução. */
export function answerDeadline(requestedAt: string): string {
  return day.format(deadlineOf(requestedAt));
}

/** O dia do prazo ainda vale inteiro. */
export function isAnswerLate(requestedAt: string, now = Date.now()): boolean {
  return now >= deadlineOf(requestedAt).setHours(24, 0, 0, 0);
}

function deadlineOf(requestedAt: string): Date {
  return new Date(Date.parse(requestedAt) + ANSWER_DAYS * DAY);
}

/** Viradas de dia no fuso de quem lê: 23h de ontem é "ontem", não "há 3 horas". */
function calendarDays(iso: string, now: number): number {
  const from = new Date(iso).setHours(0, 0, 0, 0);
  const to = new Date(now).setHours(0, 0, 0, 0);
  return Math.round((to - from) / DAY);
}

@Pipe({ name: 'relativeDate' })
export class RelativeDatePipe implements PipeTransform {
  transform(iso: string): string {
    return relativeDate(iso);
  }
}

/** "2027-01-04" vira "04/01/2027". É um dia civil, não um instante: `Date` o mudaria com o fuso. */
export function formatCalendarDate(date: string): string {
  return date.split('-').reverse().join('/');
}

@Pipe({ name: 'calendarDate' })
export class CalendarDatePipe implements PipeTransform {
  transform(date: string): string {
    return formatCalendarDate(date);
  }
}

/** `long`: "1 de janeiro de 2027 às 10:30". `short`: "01/01/2027, 10:30". */
@Pipe({ name: 'fullDate' })
export class FullDatePipe implements PipeTransform {
  transform(iso: string, size: 'long' | 'short' = 'long'): string {
    return (size === 'long' ? absolute : compact).format(new Date(iso));
  }
}

// Glass: translucent panels over the aurora backdrop (src/Aurora.tsx), with a lighter top edge like macOS.
export const c = {
  bg: '#07080F',
  card: 'rgba(255,255,255,0.065)',
  cardHi: 'rgba(255,255,255,0.11)',
  sheet: '#141626', // solid: pop-up sheets over a dimmed screen
  text: '#F4F5FA',
  dim: '#A0A6BA',
  accent: '#A394FF',
  accentSoft: 'rgba(139,124,255,0.18)',
  teal: '#5EE6D8',
  tealSoft: 'rgba(79,209,197,0.16)',
  good: '#45E09A',
  goodSoft: 'rgba(61,214,140,0.16)',
  bad: '#FF7685',
  badSoft: 'rgba(255,107,122,0.16)',
  warn: '#FFD36B',
  warnSoft: 'rgba(255,200,87,0.16)',
  border: 'rgba(255,255,255,0.12)',
  edge: 'rgba(255,255,255,0.24)', // the lit top edge of a glass panel
};

/** A glass panel: spread into a style. */
export const glass = {
  backgroundColor: c.card,
  borderWidth: 1,
  borderColor: c.border,
  borderTopColor: c.edge,
} as const;

export const radius = { sm: 10, md: 14, lg: 20, xl: 28, pill: 999 };

export const scoreColor = (s: number) => (s >= 80 ? c.good : s >= 65 ? c.accent : s >= 50 ? c.warn : c.dim);

/** A stable, pleasant color per company for its avatar. */
const AVATAR = ['#8B7CFF', '#4FD1C5', '#F78FB3', '#FFB86B', '#6BB8FF', '#3DD68C', '#C792EA', '#FF8A65'];
export const avatarColor = (name: string) => {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  return AVATAR[h % AVATAR.length];
};

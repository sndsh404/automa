export const c = {
  bg: '#090A0F',
  card: '#13151C',
  cardHi: '#1B1E28',
  text: '#F2F4F8',
  dim: '#8C92A4',
  accent: '#8B7CFF',
  accentSoft: 'rgba(139,124,255,0.14)',
  teal: '#4FD1C5',
  tealSoft: 'rgba(79,209,197,0.14)',
  good: '#3DD68C',
  goodSoft: 'rgba(61,214,140,0.14)',
  bad: '#FF6B7A',
  badSoft: 'rgba(255,107,122,0.14)',
  warn: '#FFC857',
  warnSoft: 'rgba(255,200,87,0.14)',
  border: '#232734',
};

export const radius = { sm: 10, md: 14, lg: 20, xl: 28, pill: 999 };

export const scoreColor = (s: number) => (s >= 80 ? c.good : s >= 65 ? c.accent : s >= 50 ? c.warn : c.dim);

/** A stable, pleasant color per company for its avatar. */
const AVATAR = ['#8B7CFF', '#4FD1C5', '#F78FB3', '#FFB86B', '#6BB8FF', '#3DD68C', '#C792EA', '#FF8A65'];
export const avatarColor = (name: string) => {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  return AVATAR[h % AVATAR.length];
};

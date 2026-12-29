import { BlurTargetView, BlurView } from 'expo-blur';
import { ComponentRef, createContext, RefObject, useContext, useRef } from 'react';
import { Image, StyleProp, StyleSheet, View, ViewStyle } from 'react-native';
import { c } from './theme';

// The aurora image is the blur target: glass panels anywhere inside a Backdrop frost the light behind them.
type Ref = ComponentRef<typeof View>;
const Target = createContext<RefObject<Ref | null> | null>(null);

/** A full-screen surface with the aurora behind it. Every screen and full-screen overlay sits in one. */
export function Backdrop({ children, style }: { children: React.ReactNode; style?: StyleProp<ViewStyle> }) {
  const ref = useRef<Ref | null>(null);
  return (
    <View style={[{ flex: 1, backgroundColor: c.bg }, style]}>
      <BlurTargetView ref={ref} style={StyleSheet.absoluteFill}>
        <Image source={require('../assets/aurora.jpg')} style={StyleSheet.absoluteFill} resizeMode="cover" />
      </BlurTargetView>
      <Target.Provider value={ref}>{children}</Target.Provider>
    </View>
  );
}

/** Frosted glass: put first inside a panel that has a border radius and overflow 'hidden'. */
export function GlassFill({ intensity = 45 }: { intensity?: number }) {
  const ref = useContext(Target);
  if (!ref) return null;
  return (
    <BlurView blurTarget={ref} intensity={intensity} tint="dark" blurMethod="dimezisBlurViewSdk31Plus"
      style={StyleSheet.absoluteFill} pointerEvents="none" />
  );
}

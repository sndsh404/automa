import { Image, StyleSheet } from 'react-native';

/** The app's backdrop: soft violet / cyan light behind the glass panels. Put it first inside a full-screen view. */
export default function Aurora() {
  return <Image source={require('../assets/aurora.jpg')} style={StyleSheet.absoluteFill} resizeMode="cover" />;
}

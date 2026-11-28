import { useEffect, useState } from "react";
import { Animated, type DimensionValue } from "react-native";

/** A loading placeholder block (the web's `animate-pulse rounded bg-muted`):
 *  a tinted box whose opacity breathes. Decorative — hidden from screen readers. */
export function SkeletonBlock({
  width,
  height,
  colour,
  radius,
  marginTop,
}: {
  width: DimensionValue;
  height: number;
  colour: string;
  radius: number;
  marginTop?: number;
}) {
  const [pulse] = useState(() => new Animated.Value(1));

  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(pulse, { toValue: 0.5, duration: 1000, useNativeDriver: true }),
        Animated.timing(pulse, { toValue: 1, duration: 1000, useNativeDriver: true }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [pulse]);

  return (
    <Animated.View
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      style={{ width, height, backgroundColor: colour, borderRadius: radius, marginTop, opacity: pulse }}
    />
  );
}

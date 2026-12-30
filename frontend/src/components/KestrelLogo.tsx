export interface KestrelLogoProps {
  size?: number;
  inverted?: boolean;
  className?: string;
}

const BIRD_BODY_PATH =
  "M13.50 20.99L18.49 23.96Q23.49 26.93 33.59 31.51Q43.70 36.09 45.60 37.64Q47.50 39.18 49.94 42.45Q52.38 45.72 55.05 48.04Q57.73 50.36 58.92 50.59Q60.11 50.83 63.73 50.30Q67.36 49.76 69.32 50.24Q71.28 50.71 72.17 51.43Q73.07 52.14 73.30 52.91Q73.54 53.69 74.19 54.34Q74.85 54.99 74.97 55.89Q75.09 56.78 74.91 57.25Q74.73 57.73 74.14 58.20L74.02 57.25L73.42 57.01Q72.83 56.78 71.88 56.90Q70.93 57.01 69.26 58.14Q67.60 59.27 65.69 61.24Q63.79 63.20 61.41 64.62Q59.04 66.05 57.01 66.76Q54.99 67.48 50.42 68.43Q45.84 69.38 42.63 73.36Q39.42 77.35 38.65 78.00Q37.87 78.65 36.39 78.83Q34.90 79.01 34.19 78.71Q33.47 78.42 33.24 77.46L31.57 77.76Q29.91 78.06 28.60 77.70Q27.29 77.35 26.64 76.81Q25.98 76.28 25.98 75.86Q25.98 75.44 32.58 70.98Q39.18 66.53 45.01 59.75L43.04 59.04Q41.08 58.32 38.94 56.78Q36.80 55.23 35.32 53.57Q33.83 51.90 32.23 48.93Q30.62 45.96 27.53 44.06Q24.44 42.15 22.12 39.89Q19.80 37.64 18.37 35.61Q16.95 33.59 16.00 31.63Q15.05 29.67 14.33 27.05Q13.62 24.44 13.50 20.99Z";

const BIRD_WING_PATH =
  "M86.50 21.23L86.50 22.83Q86.50 24.44 86.20 26.04Q85.91 27.65 85.25 29.49Q84.60 31.33 83.59 33.18Q82.58 35.02 80.32 37.64Q78.06 40.25 74.97 42.75Q71.88 45.24 69.74 48.57L67.30 48.45Q64.86 48.34 61.95 48.81Q59.04 49.29 55.94 47.15L57.25 45.18Q58.56 43.22 60.88 40.85Q63.20 38.47 69.91 34.13Q76.63 29.79 86.50 21.23Z";

/**
 * Kestrel Softwares brand emblem: an unmistakable monochrome silhouette of a
 * soaring kestrel falcon with swept wings, hooked beak, and notched tail.
 */
export function KestrelLogo({
  size = 28,
  inverted = false,
  className = "",
}: KestrelLogoProps) {
  const tileFill = inverted ? "#FFFFFF" : "#111111";
  const birdFill = inverted ? "#111111" : "#FFFFFF";

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={className}
    >
      <rect width="100" height="100" rx="24" fill={tileFill} />
      <path d={BIRD_BODY_PATH} fill={birdFill} />
      <path d={BIRD_WING_PATH} fill={birdFill} />
    </svg>
  );
}

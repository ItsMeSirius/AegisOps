export interface AegisLogoProps {
  size?: number;
  inverted?: boolean;
  className?: string;
}

/**
 * AegisOps geometric emblem: an architectural shield perimeter framing a crisp
 * tapered "A" chevron and a central approval core dot.
 */
export function AegisLogo({
  size = 28,
  inverted = false,
  className = "",
}: AegisLogoProps) {
  const tileFill = inverted ? "#FFFFFF" : "#111111";
  const strokeColor = inverted ? "#111111" : "#FFFFFF";

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={className}
    >
      <rect width="32" height="32" rx="8" fill={tileFill} />
      <path
        d="M16 6.2L24.5 11v6.2c0 4.6-3.6 7.8-8.5 9.6-4.9-1.8-8.5-5-8.5-9.6V11L16 6.2z"
        stroke={strokeColor}
        strokeWidth="1.75"
        strokeLinejoin="round"
      />
      <path
        d="M12.2 20.6L16 11.4l3.8 9.2"
        stroke={strokeColor}
        strokeWidth="1.85"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="16" cy="18.2" r="1.45" fill={strokeColor} />
    </svg>
  );
}

import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors whitespace-nowrap",
  {
    variants: {
      variant: {
        default: "border-transparent bg-[#111111] text-white",
        secondary: "border-black/[0.08] bg-[#ECEBE8] text-[#292524]",
        outline: "border-black/[0.12] bg-white text-[#4A4A45]",
        destructive: "border-[#E7CFCB] bg-[#F4E8E6] text-[#6B241D]",
        success: "border-[#CEDFD6] bg-[#E6EFEA] text-[#1D4031]",
        warning: "border-[#E7D8C3] bg-[#F4ECE0] text-[#6B4211]",
        info: "border-[#CEDAE8] bg-[#E6ECF3] text-[#1D3557]",
        purple: "border-[#D5D3CD] bg-[#141413] text-[#F8F7F5]",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <div className={cn(badgeVariants({ variant }), className)} {...props} />;
}

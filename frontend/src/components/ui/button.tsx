import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-full text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-1 disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "bg-[#111111] text-white shadow-sm hover:bg-[#292927]",
        destructive: "bg-[#B83227] text-white shadow-sm hover:bg-[#9B281F]",
        outline:
          "border border-black/[0.12] bg-white text-[#111111] shadow-sm hover:bg-[#F3F2EF]",
        secondary: "bg-[#ECEBE8] text-[#111111] hover:bg-[#E2E0DA]",
        ghost: "text-[#4A4A45] hover:bg-[#ECEBE8] hover:text-[#111111]",
        link: "text-[#111111] underline-offset-4 hover:underline",
        success: "bg-[#2D6A4F] text-white shadow-sm hover:bg-[#23543E]",
      },
      size: {
        default: "h-9 px-4 py-2",
        sm: "h-8 px-3.5 text-xs",
        lg: "h-10 px-6",
        icon: "h-9 w-9",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";
    return (
      <Comp
        className={cn(buttonVariants({ variant, size, className }))}
        ref={ref}
        {...props}
      />
    );
  }
);
Button.displayName = "Button";

export { Button, buttonVariants };

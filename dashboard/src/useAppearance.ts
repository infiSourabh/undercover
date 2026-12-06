import { useEffect, useState } from "react";
import {
  applyAppearance,
  readAppearance,
  subscribeAppearance,
} from "./appearance";
import type { Appearance } from "./appearance";

export function useAppearance(): Appearance | null {
  const [choice, setChoice] = useState<Appearance | null>(readAppearance());

  useEffect(() => {
    applyAppearance(choice);
  }, [choice]);

  useEffect(() => {
    return subscribeAppearance(() => {
      setChoice(readAppearance());
    });
  }, []);

  return choice;
}

import { isAxiosError } from "axios";

export function errorText(error: unknown) {
  return isAxiosError(error) ? String(error.response?.data?.detail ?? error.message) : String(error);
}

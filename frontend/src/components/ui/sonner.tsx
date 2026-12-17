import { Toaster as Sonner, type ToasterProps } from "sonner";

function Toaster(props: ToasterProps) {
  return <Sonner theme="dark" richColors closeButton {...props} />;
}

export { Toaster };

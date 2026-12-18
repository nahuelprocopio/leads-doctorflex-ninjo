# Leads DoctorFlex a Ninjo

Cada 5 minutos, GitHub entra al panel de DoctorFlex con un usuario propio, lee la tabla de Leads y le manda los nuevos al bot de Ninjo por su API. Ninjo los carga como contacto y les escribe por WhatsApp.

- `enviar_leads.py`: el script.
- `enviados.json`: números de lead ya enviados. Arranca con los leads de prueba (#1 a #5) marcados como enviados, para que no se manden.
- `.github/workflows/leads.yml`: la programación cada 5 minutos.

## Puesta en marcha

1. **Usuario del panel.** En el panel de DoctorFlex, en Usuarios › Nuevo usuario, creá uno con rol Administrador y un mail exclusivo para esto.
2. **Repositorio.** En GitHub, creá un repositorio nuevo y subí estos archivos, incluida la carpeta `.github`.
   - **Público:** los minutos de GitHub Actions son ilimitados, así que puede correr cada 5 minutos. El código no tiene datos sensibles: las claves van como secrets cifrados y `enviados.json` solo guarda números.
   - **Privado:** el plan gratis trae 2.000 minutos por mes, que alcanzan para correr más o menos cada 1 hora. En ese caso cambiá el cron de `leads.yml` a `"0 * * * *"`.
3. **Secrets.** En el repositorio, entrá a Settings › Secrets and variables › Actions › New repository secret y cargá:
   - `PANEL_EMAIL`: el mail del usuario del paso 1.
   - `PANEL_PASSWORD`: su contraseña.
   - `NINJO_TOKEN`: el token de Ninjo, sin la palabra "Bearer".
4. **Permisos.** En Settings › Actions › General › Workflow permissions, elegí **Read and write permissions**, para que pueda guardar `enviados.json`.
5. **Prueba.** En Actions › "Leads DoctorFlex a Ninjo", tocá **Run workflow** y revisá el log. Tiene que decir "Leads en el panel: N | nuevos: M" y "Ninjo respondio 200".

## Si algo falla

La corrida queda en rojo y GitHub te manda un mail.

- "No se pudo iniciar sesion": cambió la contraseña del usuario o el login del panel.
- "La tabla de Leads cambio de formato": cambiaron el diseño del panel y hay que ajustar `parsear_fila`.
- "rechazados": Ninjo no aceptó algunos leads. Se reintentan solos en la próxima corrida.

GitHub pausa las tareas programadas de un repositorio después de 60 días sin actividad. Cada lead enviado genera un commit, así que mientras entren leads no debería pausarse.

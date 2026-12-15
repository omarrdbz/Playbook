# Inventario de accesos de Azure DevOps Services

Un solo script, `inventario_ado.py`, consulta una organización autorizada y exporta **nueve CSV y un panel interactivo autónomo**. Sirve para preparar la certificación por proyecto, revisar licencias, investigar acumulación de accesos y planear la conciliación con Microsoft Entra ID. Usa únicamente GET. Ningún hallazgo cambia una licencia, un grupo o un permiso.

## Ejecución

Necesitas Python 3.11 o posterior, una terminal y un PAT de la organización. El script usa solo la biblioteca estándar. En PowerShell, desde la carpeta que contiene el archivo, ejecuta uno de estos ejemplos.

```powershell
python .\inventario_ado.py mi-organizacion
python .\inventario_ado.py mi-organizacion --dias 120 --salida C:\Auditoria\ado
python .\inventario_ado.py --help
```

Sustituye `mi-organizacion` por el segmento que sigue a `https://dev.azure.com/`. Pega el PAT en el aviso oculto y presiona Enter. Si el proceso ya recibe `AZDO_PAT` de un gestor de secretos, el script usa esa variable y omite el aviso. Evita introducir el token en comandos, archivos de configuración o chats.

El programa restringe las consultas a `dev.azure.com`, `vssps.dev.azure.com` y `vsaex.dev.azure.com`. Usa HTTPS, bloquea redirecciones y se autentica con el PAT. No consulta almacenes de credenciales, valores de variables, contenido de conexiones de servicio, claves ni APIs de tokens. Registra el avance y los conteos con `logging` en la consola. No registra cabeceras, cuerpos HTTP ni el PAT. Los nombres, correos, descripciones y accesos exportados son sensibles. Restringe el acceso a la carpeta y aplica la retención de tu organización.

## Uso del panel local

Al terminar, abre con doble clic `dashboard.html` en la carpeta UTC que indica la consola. Usa una versión reciente de Edge o Chrome con JavaScript habilitado. Puedes copiar el HTML a otra carpeta y abrirlo sin conexión. Contiene sus propios datos, estilos y gráficos. No necesita servidor, paquetes adicionales, PAT ni acceso a los CSV para visualizarse.

**Uso privado del propietario.** El HTML contiene el inventario completo de la organización visible para la cuenta. La compresión reduce el tamaño del archivo y no cifra el contenido. Quien tenga una copia podrá ver todos los datos. Conserva el archivo y las descargas en una ubicación de acceso restringido. Los filtros cambian la vista y no limitan el acceso.

| Sección | Cómo usarla |
|---|---|
| Resumen | Selecciona indicadores, segmentos de licencias, intervalos de actividad o motivos de revisión para abrir los registros correspondientes. El intervalo de inactividad respeta `--dias`. |
| Usuarios | Busca por correo, nombre o UPN y selecciona una fila. La ficha agrupa proyectos, rutas, hallazgos y un enlace a las ACL del titular. |
| Proyectos | Abre un proyecto para revisar sus grupos y usuarios únicos. Las membresías administrativas probables requieren validación. |
| Grupos | Cambia a **Membresías** o abre la ficha de un grupo para ver sus miembros y los grupos superiores. Las rutas muestran nombres y conservan los descriptores en el detalle. |
| Licencias | Cambia entre asignaciones y reglas. Filtra por origen o revisa usuarios con licencia sin proyecto visible. |
| Identidades de servicio | Consulta cada cuenta técnica, sus membresías y los campos de origen. |
| Permisos | Filtra las acciones prioritarias, el recurso mediante búsqueda y los tres niveles de permisos. Los datos de ACL se descomprimen al entrar por primera vez. |
| Hallazgos | Abre los candidatos de revisión, consulta información adicional por categoría y exporta los registros filtrados. |
| Certificación | **Usuarios por proyecto** muestra el estado de conciliación por cuenta y proyecto. **Evidencias** permite filtrar por rol estándar, fuente, resolución y membresía. El panel prepara la revisión y no registra aprobaciones ni cambia accesos. |

Los encabezados ordenan la tabla. **Exportar CSV** descarga todas las filas filtradas, incluidas las demás páginas, en UTF-8 con BOM. Las vistas de origen conservan las columnas del CSV correspondiente. La vista consolidada tiene columnas propias descritas en el diccionario. Cierra las fichas con **Esc**. Usa **Volver** para recuperar la vista anterior y **Limpiar** para quitar todos los filtros de la vista actual.

El panel refleja una única ejecución. Para actualizarlo, vuelve a ejecutar el script con conexión a Azure DevOps. Si aparece **Cobertura parcial**, revisa primero las consultas fallidas. La ausencia de errores tampoco garantiza visibilidad total. Organizaciones con muchas rutas o ACL pueden requerir más memoria y tiempo de carga en el navegador. Los nueve CSV siguen disponibles por separado.

El archivo `dashboard_ejemplo.html` incluido en el paquete utiliza exclusivamente datos ficticios. Prueba a buscar **Ana Ríos** en Usuarios y a revisar sus rutas hacia **Banca digital**. No es necesario copiar el ejemplo junto al script.

## Alcances del PAT

Crea un PAT de corta duración limitado a la organización. Los permisos de la cuenta también restringen los resultados. Revisa las [instrucciones de Microsoft para PAT](https://learn.microsoft.com/en-us/azure/devops/organizations/accounts/use-personal-access-tokens-to-authenticate?view=azure-devops) y el [catálogo de alcances](https://learn.microsoft.com/en-us/azure/devops/integrate/get-started/authentication/oauth?view=azure-devops).

| Alcance de lectura | Uso |
|---|---|
| Graph (read) · `vso.graph` | Usuarios, grupos, principales de servicio, claves de almacenamiento y membresías de Azure DevOps. |
| Project and team (read) · `vso.project` | Proyectos visibles para la cuenta. |
| Member entitlement management (read) · `vso.memberentitlementmanagement` | Accesos, licencias, reglas y asignaciones de proyecto. |
| Identity (read) · `vso.identity` | Opcional para traducir los descriptores antiguos de las ACL a descriptores Graph. Si falla se conserva el descriptor original. |

**ACL y privilegio mínimo.** Las referencias de consulta de espacios de seguridad y ACL documentan autenticación por PAT. El catálogo publica `vso.security_manage` con facultades de escritura. No se recomienda concederlo para esta ejecución de lectura. El script intenta los GET con el PAT entregado. Si la cuenta o el PAT carecen de acceso, conserva las demás tablas y registra la falta de cobertura. Un código 401 o 403 puede deberse a autenticación, alcance, permisos de la cuenta o políticas. Verifica esos puntos con el administrador sin ampliar privilegios automáticamente.

## Cómo leer la salida

Cada ejecución crea su propio directorio UTC, por ejemplo `output/2026-12-14T160000Z/`. Si coincide el segundo, agrega microsegundos. Los CSV llevan BOM UTF-8, comas, encabezados y fechas UTC. Para Excel usa **Datos → Desde texto/CSV**, selecciona UTF-8 y coma e importa los identificadores como texto. Para reducir el riesgo de fórmulas se antepone un apóstrofo a textos que empiezan por `=`, `+`, `-` o `@` incluso tras espacios. Si un CSV excede el límite de filas de la hoja, usa una herramienta que lea el archivo completo.

| Archivo | Qué representa cada fila |
|---|---|
| `01_users.csv` | Cuenta de usuario, estado en Azure DevOps, licencia y actividad en la organización. |
| `02_projects.csv` | Proyecto visible en cualquier estado salvo eliminado. |
| `03_groups.csv` | Grupo visible y su ámbito cuando hay evidencia. |
| `04_memberships.csv` | Relación directa o camino indirecto de un sujeto a un grupo. |
| `05_project_access.csv` | Una evidencia de acceso o pertenencia por usuario y proyecto. |
| `06_group_rules.csv` | Regla y asociación proyecto/rol. Una regla sin proyectos también aparece. |
| `07_service_identities.csv` | Identidad de servicio visible, con licencia y proyectos cuando se reportan. |
| `08_permissions.csv` | Acción definida por el espacio de seguridad para una entrada de ACL visible. |
| `09_findings.csv` | Candidato a revisión, registro informativo o incidencia de cobertura. Filtra `requires_review=True` para reproducir la vista inicial. |

Consulta el [diccionario de datos](DICCIONARIO.md) para el origen, tipo y límites de cada columna.

### Orden de revisión

1. Revisa el código de salida en `$LASTEXITCODE`. **0** indica que las consultas terminaron sin errores detectados dentro del alcance visible. **2** indica cobertura parcial. **1** indica que no hubo consultas exitosas o que la ejecución se interrumpió. Un uso inválido de la línea de comandos también devuelve 2, antes de crear los archivos.
2. En `09_findings.csv`, filtra primero `classification=cobertura_parcial`. Una consulta fallida puede dejar solo encabezados. Consulta también `conciliar_grupo_entra`, `proyecto_sin_grupos_visibles` y `sin_acl_visibles`. Un resultado vacío por sí solo no demuestra ausencia de acceso.
3. En `05_project_access.csv`, filtra por `project_id`. Para contar personas únicas usa el par `user_id, project_id` y revisa identificadores faltantes con `descriptor`. Conserva las filas de evidencia para explicar cada acceso. `entitlement` proviene de la asignación reportada por Azure DevOps y `membresia` de una ruta hacia un grupo del proyecto. Pueden coexistir para la misma persona. La pertenencia indica una relación con el proyecto y requiere validación antes de certificar permisos.
4. Sigue `path` en `04` y busca los descriptores en `01`, `03` y `07`. Revisa `rule_ids` en `06`. Una regla puede estar pendiente o haber fallado. Las reglas por sí solas no se expanden a accesos concedidos.
5. Para revisar acciones sensibles filtra `priority=True` en `08`. Conserva el recurso, el descriptor original y las máscaras. Por último, revisa los demás candidatos de `09` con el responsable. El informe no determina incumplimientos.

## Cómo priorizar los hallazgos

Abre **Hallazgos** desde el menú. La vista inicial aplica **Requiere revisión → Sí** y coloca primero los riesgos de acceso, dando prioridad a cuentas invitadas o que superan el umbral de inactividad. El contador muestra registros, no usuarios únicos. Los totales superiores corresponden a la extracción completa. La cifra sobre la tabla y la descarga corresponden al filtro actual.

| Categoría | Qué incluye | Qué revisar |
|---|---|---|
| Riesgos de acceso | Roles administrativos, pertenencia probable a grupos administradores y permisos sensibles explícitos de una cuenta de usuario. | Confirma que el rol sigue justificado. Consulta la ficha, las rutas y las entradas de ACL del recurso. |
| Revisión de accesos | Asignaciones sin ruta, asignaciones que dependen de Entra y cuentas pendientes sin fecha de acceso registrada. | Valida procedencia, necesidad y estado de la invitación. |
| Optimización | Inactividad superior a `--dias`, licencias sin proyecto visible y grupos posiblemente personalizados sin miembros visibles. | Comprueba la cobertura y el uso previsto antes de proponer cambios. |
| Información y calidad de datos | Observaciones ordinarias, errores de cobertura y casos técnicos. | Revisa identidades sin resolver, ciclos, vínculos duplicados, proyectos sin ID y fechas inválidas o futuras. Los demás registros de esta categoría quedan fuera del contador. |

**Informativos** muestra las observaciones sin acción sugerida. **Todos** incluye además los candidatos y las incidencias de cobertura. Seleccionar una tarjeta de categoría abre todos sus registros. Puedes combinar **Categoría**, **Requiere revisión**, **Clasificación** y **Motivo**. El aviso de **Cobertura parcial** conserva su contador propio y lleva a las consultas fallidas. Revísalo antes de interpretar ausencias.

### Cómo se distinguen los casos

- **Membresía directa ordinaria.** Pertenecer directamente a Readers, Contributors o un equipo es informativo. Las relaciones continúan en `04_memberships.csv` y en Grupos → Membresías. Una entrada de ACL individual es una evidencia distinta.
- **Administración.** Las rutas directas e indirectas hacia un mismo grupo administrador se resumen en un candidato por usuario y grupo. El detalle muestra cuántas hay de cada tipo y si interviene Entra. Al abrirlo, selecciona **Ver rutas a este grupo**. Si una asignación de administrador se empareja con el grupo, no se duplica el aviso por la segunda fuente. Los nombres estándar son indicios que requieren validación.
- **Permiso individual sensible.** Se genera un candidato por acción prioritaria, entrada de ACL y recurso cuando la identidad se resuelve como usuario y el estado explícito es `Allow`. Usa **Ver permisos explícitos** para contrastar las máscaras originales en 08. Los permisos únicamente heredados, las entradas de grupo y los permisos efectivos por sí solos no activan este motivo.
- **Grupos sin miembros visibles.** Una consulta correcta con cero vínculos se registra como informativa si el grupo parece predeterminado, es de Entra o su clase se desconoce. Si parece personalizado, se incluye en Optimización. Los nombres traducidos y los equipos pueden producir coincidencias imperfectas. Una consulta fallida deja el conteo como **Sin confirmar** y genera una incidencia de cobertura. Un grupo vacío puede ser intencional.
- **Activación.** Una cuenta `pending` con fecha de acceso utilizable figura como **Pendiente con acceso registrado**, incluso con cero días transcurridos. Ese dato es informativo y no modifica el estado devuelto por Azure DevOps. `pendingDisabled` se muestra como deshabilitado. Los indicadores de usuarios del resumen cuentan personas por motivo y pueden solaparse.

En el ejemplo ficticio, busca **María Ríos** para comprobar la actividad del mismo día. Filtra **Grupo sin miembros visibles** en Informativos para ver Build Administrators y en Optimización para ver Operaciones.

## Conciliación de accesos por proyecto

**Para aplicar el cambio a una extracción anterior, vuelve a ejecutar el script.** El HTML y los CSV anteriores permanecen intactos. La nueva ejecución conserva ambos orígenes en `05_project_access.csv` y resuelve cada asignación después de recorrer las membresías de esa cuenta.

Por ejemplo, una fila de **Project Contributors** y otra de **Contributors** pueden describir el mismo acceso. En **Certificación → Usuarios por proyecto** se cuenta una persona y se muestran dos evidencias. Abre su ficha o cambia a **Evidencias** para revisar el origen y las rutas. Un filtro de estado por proyecto se conserva al pasar a Evidencias. La columna Resolución de cada evidencia puede diferir del estado global del proyecto.

| Tipo de rol declarado por Azure DevOps | Grupo de seguridad esperado en el proyecto |
|---|---|
| `projectReader` | Readers |
| `projectContributor` | Contributors |
| `projectAdministrator` | Project Administrators |

El cruce exige el mismo descriptor de usuario, el mismo ID de proyecto y una ruta que llegue al descriptor del grupo candidato. El grupo debe ser de origen VSTS, tener ámbito de proyecto y ser el único con ese nombre estándar en el proyecto. El nombre se compara sin distinguir mayúsculas y se eliminan los espacios de los extremos. El tipo de rol sale de `group.groupType`. Un nombre libre como “Project Readers” no basta para atribuir un rol. No se interpretan roles personalizados, nombres traducidos ni identificadores ausentes por semejanza.

**Conciliado expresa compatibilidad entre las fuentes.** Azure DevOps no devuelve el descriptor del grupo en el rol del entitlement. Los nombres estándar siguen siendo una heurística y una ruta compatible no demuestra la causa exacta de la concesión ni el permiso efectivo. Se preservan el tipo de herencia que declara Azure DevOps y cada ruta observada.

| Estado | Interpretación y acción |
|---|---|
| Conciliado | Coincidencia con al menos una ruta sin grupos Entra. No se genera un hallazgo por procedencia. |
| Ruta visible | Graph muestra una membresía de proyecto sin una asignación emparejada. |
| Asignación no heredada | Azure DevOps indica `notInherited` y no se ha establecido una coincidencia. No exige localizar una ruta anidada. |
| Conciliar en Entra | La ruta pasa por Entra. Si todas las rutas compatibles dependen de Entra, la asignación recibe este estado y el aviso informativo `conciliar_acceso_entra`. |
| Asignación sin ruta | Falta una ruta compatible, el grupo no es inequívoco o el rol no tiene equivalencia automática. El hallazgo `asignacion_sin_ruta` indica el motivo y el rol. |
| Proyecto sin identificar | Falta `projectRef.id`. Se registra `proyecto_sin_identificar` aunque el nombre coincida. |
| Cobertura insuficiente | Faltan datos para evaluar la relación. Revisa los fallos del catálogo de grupos, de asignaciones, de membresías del grupo o sus subgrupos, cortes de rutas y descriptores ausentes. |

**Varias rutas o roles.** Cada evidencia conserva su fila. Una ruta adicional por Entra mantiene su marca de conciliación incluso cuando otra ruta independiente permite conciliar el rol. Una coincidencia de Readers nunca cierra una excepción de Contributors. La ficha del proyecto prioriza, en orden, proyecto sin identificar, asignación sin ruta, cobertura insuficiente, conciliación en Entra, conciliado, asignación no heredada y ruta visible. Si falla la lectura de asignaciones de usuario, las rutas ya observadas se mantienen y el resumen indica la falta de cobertura.

El aviso genérico `acceso_por_aclarar` se sustituyó por los motivos específicos anteriores. Los avisos de conciliación idénticos se deduplican por cuenta, código, referencia y detalle. Los hallazgos independientes, como una membresía administrativa, se conservan. Para comprobarlo en el ejemplo, abre **Banca digital** y compara a **Ana Pérez** (un rol sin ruta), **Ana López** (Contributors conciliado en ese proyecto) y **Ana Ríos** (ruta administrativa por Entra).

## Criterios y límites

- Se paginan proyectos e identidades Graph con el encabezado de continuación y los derechos de usuarios con `continuationToken` del cuerpo. Se detecta la repetición de tokens. Se reintentan hasta tres veces errores transitorios, incluido 429. Las consultas son secuenciales. Hay una lectura de membresías por grupo, lecturas de ID cuando falta la clave y lecturas por principal de servicio. Una organización grande puede tardar. Las APIs no ofrecen una instantánea transaccional común.
- La inactividad se calcula en días completos UTC desde `lastAccessedDate` **en la organización**. Se marca al superar `--dias` (90 por defecto). Fechas ausentes, de año 1 o inválidas quedan vacías. Una fecha futura se señala sin calcular días. La licencia sin proyecto visible es una pista para revisar la cobertura. No implica que se pueda retirar.
- **Estado y actividad** en Usuarios se calcula por separado de `ado_status`. El resumen distingue **Pendientes con acceso registrado** (estado `pending` y fecha válida, incluido el día de la extracción) de **Pendientes sin acceso registrado** (estado `pending` y fecha ausente o centinela). Una cuenta con acceso antiguo puede figurar además en inactividad. Las cuentas `pendingDisabled` y `disabled` se muestran como deshabilitadas y quedan fuera de ambas listas. Las fechas futuras o ilegibles quedan para revisión.
- En el ejemplo, filtra **Pendientes con acceso registrado** para ver una cuenta con cero días de inactividad. Contrasta los casos con la misma cuenta en **Organization settings → Users** y verifica la fecha de extracción. [Microsoft explica que Last Access también recoge uso mediante Git, IDE o Azure Artifacts](https://learn.microsoft.com/en-us/azure/devops/organizations/accounts/faq-user-and-permissions-management?view=azure-devops). Esta fecha por sí sola no demuestra un inicio de sesión interactivo ni permite decidir una baja.
- `ado_status` refleja el estado de acceso en Azure DevOps. El estado de la cuenta en Entra queda sin consultar. El nombre principal de una cuenta AAD se conserva como UPN informado por el proveedor y puede diferir del correo. Las cuentas de usuario pueden incluir automatizaciones sin atributos distintivos.
- El ámbito usa el dominio de los grupos VSTS observado en los ejemplos oficiales. Los nombres de grupos integrados en inglés solo dan indicios. Las traducciones, cambios de nombre, equipos y coincidencias con grupos personalizados requieren revisión. Un dominio de Entra no identifica un proyecto.
- Graph de Azure DevOps solo permite profundidad 1 en esta consulta. Se solicita `direction=down`, se eliminan aristas repetidas y se recorren rutas simples, sin volver a visitar un nodo en la misma ruta. Las referencias desconocidas se conservan como relaciones directas y se detiene su expansión. El límite de 50 000 expansiones por sujeto protege contra grafos combinatorios y genera una incidencia si trunca rutas. Las rutas distintas son evidencias distintas.
- Cada grupo AAD se señala para conciliación aunque no tenga miembros visibles. Las rutas que atraviesan esos grupos reflejan solo vínculos observados. Para confirmar miembros y estado de cuenta se necesitará Microsoft Graph con autorización independiente. El PAT de Azure DevOps se usa exclusivamente en Azure DevOps.
- La API de principales de servicio puede incluir identidades administradas. Se preservan los metadatos devueltos. Para confirmar el subtipo se requiere contrastar `origin_id` con [servicePrincipalType en Microsoft Graph](https://learn.microsoft.com/en-us/graph/api/resources/serviceprincipal). En esta versión se agrupan como `service_principal`. Las cuentas Build se identifican por el dominio Build de VSTS y las de autoridad local se marcan como probables.
- Las membresías directas ordinarias son informativas. Las asignaciones de proyecto con `notInherited` se consultan en 05. `assignmentSource=unknown` no prueba una asignación directa de licencia.

### Alcance de la auditoría de permisos

`audit_permissions` y `NAMESPACES` en el mismo script son el punto de extensión. La función consulta el catálogo y las ACL con `includeExtendedInfo=true`, conserva las máscaras y usa los bits devueltos por el servidor. No genera informes mediante POST ni combina permisos de grupos para atribuirlos a personas.

| Categoría | Evidencia y límite |
|---|---|
| Organización y proyectos | ACL de Collection y Project. Las membresías administrativas se revisan aparte. |
| Git y políticas de ramas | ACL de Git Repositories, incluidas acciones EditPolicies, PolicyExempt, PullRequestBypassPolicy, ForcePush y ManagePermissions. El contenido de las políticas queda fuera. |
| Pipelines | ACL de Build, incluidas EditBuildDefinition y DeleteBuildDefinition. Quedan fuera las autorizaciones pipeline–recurso y las versiones clásicas de Release. |
| Agent Pools, Service Connections y Environments | ACL de DistributedTask, ServiceEndpoints y Environment. No representan necesariamente todas las asignaciones de roles ni autorizaciones. |
| Variable Groups | Library combina grupos de variables y archivos seguros. Se conserva la categoría Library sin adjudicar cada entrada a un tipo de recurso. No se abren los recursos. |

Los estados explícitos, heredados y efectivos se leen por separado. `Not set` requiere las dos máscaras del nivel sin el bit. `No reportado` indica datos insuficientes. Si ambas máscaras contienen el bit se conservan ambas señales. `effective_reported` se limita a la entrada y al recurso devueltos. No se extrapola a otros usuarios o recursos. La ausencia de una entrada no determina un permiso. Para ampliar la cobertura se deben verificar métodos GET oficiales para cada recurso o importar un informe oficial autorizado, manteniendo identificada su fuente.

## Referencias oficiales de Microsoft

- [Proyectos](https://learn.microsoft.com/en-us/rest/api/azure/devops/core/projects/list?view=azure-devops-rest-7.1)
- [Usuarios](https://learn.microsoft.com/en-us/rest/api/azure/devops/graph/users/list?view=azure-devops-rest-7.1)
- [Grupos](https://learn.microsoft.com/en-us/rest/api/azure/devops/graph/groups/list?view=azure-devops-rest-7.1)
- [Membresías](https://learn.microsoft.com/en-us/rest/api/azure/devops/graph/memberships/list?view=azure-devops-rest-7.1)
- [Claves de almacenamiento](https://learn.microsoft.com/en-us/rest/api/azure/devops/graph/storage-keys/get?view=azure-devops-rest-7.1)
- [Principales de servicio](https://learn.microsoft.com/en-us/rest/api/azure/devops/graph/service-principals/list?view=azure-devops-rest-7.1)
- [Asignaciones de usuarios](https://learn.microsoft.com/en-us/rest/api/azure/devops/memberentitlementmanagement/user-entitlements/search-user-entitlements?view=azure-devops-rest-7.1)
- [Reglas de grupo](https://learn.microsoft.com/en-us/rest/api/azure/devops/memberentitlementmanagement/group-entitlements/list?view=azure-devops-rest-7.1)
- [Asignaciones de principales de servicio](https://learn.microsoft.com/en-us/rest/api/azure/devops/memberentitlementmanagement/service-principal-entitlements/get?view=azure-devops-rest-7.1)
- [Identidades para ACL](https://learn.microsoft.com/en-us/rest/api/azure/devops/ims/identities/read-identities?view=azure-devops-rest-7.1)
- [Espacios de seguridad](https://learn.microsoft.com/en-us/rest/api/azure/devops/security/security-namespaces/query?view=azure-devops-rest-7.1)
- [Listas de control de acceso](https://learn.microsoft.com/en-us/rest/api/azure/devops/security/access-control-lists/query?view=azure-devops-rest-7.1)
- [Catálogo de permisos y grupos](https://learn.microsoft.com/en-us/azure/devops/organizations/security/permissions?view=azure-devops)
- [Referencia de espacios y acciones](https://learn.microsoft.com/en-us/azure/devops/organizations/security/namespace-reference?view=azure-devops)
- [Acceso por reglas de grupo](https://learn.microsoft.com/en-us/azure/devops/organizations/accounts/assign-access-levels-by-group-membership?view=azure-devops)
- [Principales de servicio e identidades administradas](https://learn.microsoft.com/en-us/azure/devops/integrate/get-started/authentication/service-principal-managed-identity?view=azure-devops)

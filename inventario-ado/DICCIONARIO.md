# Diccionario de datos del inventario de accesos

### Campos adicionales de la vista interactiva

El panel conserva los nueve CSV originales. Al descargar **Certificación → Usuarios por proyecto** se obtiene una tabla adicional agrupada por descriptor de usuario y proyecto. Si falta el descriptor se usa el ID de usuario. Si falta el ID de proyecto se usa el nombre disponible. Las filas sin identificador de proyecto fiable requieren revisión manual. Esta descarga conserva `user_id`, `descriptor`, `name`, `email`, `project_id`, `project`, `license`, `last_org_access_utc`, `organization` y `extracted_utc` de 05.

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `_routes` | Entero | Conteo de filas de 05 por cuenta y proyecto | Cantidad de evidencias, incluidas asignaciones sin ruta. Puede haber varias para el mismo acceso. |
| `_admin` | Texto | Rol projectAdministrator de 05 o coincidencia del usuario y grupo con membresía administrativa probable de 09 | Revisar si hay algún indicio. Sin indicio significa que no se encontró evidencia en estas fuentes. No determina el permiso efectivo. |
| `project_resolution` | Texto | Resumen del campo homónimo de 05 | Estado consolidado por cuenta y proyecto. Véanse las prioridades en el [README](README.md#conciliación-de-accesos-por-proyecto). |

Los demás conteos y filtros calculados en pantalla no se añaden a los CSV originales. En Proyectos, los usuarios se cuentan por identidad única en 05 y los grupos por proyecto de 03. Los posibles administradores usan el mismo criterio que `_admin`. Los miembros directos por grupo se cuentan por descriptor único en 04. El resumen de actividad toma `inactive_days` de 01 y separa los registros sin fecha utilizable. Cada motivo de revisión cuenta personas distintas dentro de ese motivo. Una persona puede figurar en varios.

Los CSV usan coma, UTF-8 con BOM y una fila de encabezados. Los campos vacíos indican que el valor no se informó, no se pudo resolver o no aplica. Las fechas se expresan en ISO 8601 UTC con sufijo `Z`. Los booleanos se escriben como `True` o `False`. Los UUID y descriptores deben importarse como texto. Los textos con posible interpretación como fórmulas pueden llevar un apóstrofo protector.

En este documento, Graph se refiere a Azure DevOps Graph. Microsoft Graph es una fuente futura. Los nombres de propiedades remiten a las [referencias oficiales del README](README.md#referencias-oficiales-de-microsoft).

En permisos, ACL significa lista de control de acceso y ACE significa entrada individual. Para cada par de máscaras, el bit presente se muestra como `Allow`, `Deny` o `Allow + Deny`. Si el bit no se observa y ambas máscaras están presentes, aparece `Not set`. Si falta alguna y no se observa el bit, aparece `No reportado`. La columna de efectivos solo usa las máscaras efectivas que entrega el servidor.

## 01_users.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `user_id` | UUID | UserEntitlement.id o Storage Keys.value | ID de la cuenta en la organización. Puede faltar si se deniega la resolución. |
| `descriptor` | Texto | Graph.descriptor o UserEntitlement.user.descriptor | Clave de relaciones Graph. En ACL se usa la traducción de Identities.subjectDescriptor o una coincidencia exacta. Puede faltar. |
| `name` | Texto | Graph.displayName o UserEntitlement.user.displayName | Nombre visible. Puede repetirse y cambiar. |
| `email` | Texto | Graph.mailAddress o UserEntitlement.user.mailAddress | Correo registrado. Puede faltar o diferir del UPN. |
| `upn` | Texto | principalName cuando origin es aad | Nombre principal devuelto por el proveedor. Sin verificación independiente en Entra. |
| `principal_name` | Texto | Graph.principalName o user.principalName | Nombre principal completo. En grupos puede incluir el ámbito y en servicios puede ser un ID. |
| `subject_kind` | Texto | GraphUser.subjectKind | Tipo de sujeto comunicado por Azure DevOps. Un valor user no garantiza que sea persona física. |
| `meta_type` | Texto | Graph.metaType o ServicePrincipalEntitlement.servicePrincipal.metaType | Subtipo del proveedor, por ejemplo member, guest o application. Puede faltar. |
| `origin` | Texto | Graph.origin o user.origin | Proveedor de identidad, por ejemplo aad, msa o vsts. No identifica la fuente de la licencia. |
| `origin_id` | Texto | Graph.originId o user.originId | Identificador en el proveedor. Puede cambiar si se revincula la identidad. |
| `entra_id` | Texto | originId solo para origin aad | ID de origen para conciliación. No se verifica contra el directorio. |
| `ado_status` | Texto | accessLevel.status | Estado en Azure DevOps, por ejemplo active, disabled, pending o pendingDisabled. Puede faltar sin entitlement. |
| `entra_status` | Texto | Constante local no_consultado | El PAT usado aquí no consulta el estado de la cuenta en Microsoft Entra ID. |
| `license` | Texto | accessLevel o licenseRule | licenseDisplayName. En su ausencia, primer tipo distinto de none entre msdnLicenseType y accountLicenseType. En reglas es la licencia prevista. |
| `account_license` | Texto | accessLevel.accountLicenseType o licenseRule.accountLicenseType | Tipo de licencia de cuenta. Puede valer none si se usa otra fuente. |
| `msdn_license` | Texto | accessLevel.msdnLicenseType o licenseRule.msdnLicenseType | Tipo de suscripción. Puede valer none. |
| `licensing_source` | Texto | accessLevel.licensingSource o licenseRule.licensingSource | Fuente comercial, por ejemplo account o msdn. Distinta del método de asignación. |
| `license_assignment` | Texto | accessLevel.assignmentSource | Origen de asignación de licencia. groupRule identifica regla. unknown y none dejan la procedencia sin determinar. |
| `rule_ids` | Lista de UUID | groupAssignments[].id | Reglas asociadas informadas por la API, separadas por barra vertical. Una lista vacía puede deberse a falta de datos. |
| `created_utc` | Fecha UTC | UserEntitlement.dateCreated | Alta en la organización. No corresponde al alta en Entra. |
| `last_org_access_utc` | Fecha UTC | UserEntitlement o ServicePrincipalEntitlement.lastAccessedDate | Último acceso a la organización. Nunca mide actividad por proyecto. Los centinelas quedan vacíos. |
| `inactive_days` | Entero | Diferencia entre extracted_utc y last_org_access_utc | Días completos transcurridos. Vacío ante fechas futuras o no utilizables. El umbral de revisión es estrictamente mayor a --dias. |
| `activity_review` | Texto | Cruce local de ado_status, lastAccessedDate e inactive_days | pendiente_con_acceso si pending tiene fecha válida, incluso con cero días. pendiente_activacion si pending carece de fecha o usa el centinela 0001-01-01. deshabilitado para pendingDisabled y disabled. activo_con_acceso o activo_sin_acceso_reciente para active según --dias. sin_informacion_suficiente en los demás casos. No modifica el estado original. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 02_projects.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `project_id` | UUID | TeamProjectReference.id, projectRef.id o sufijo del dominio TeamProject | ID del proyecto en minúsculas. Un grupo puede referirse a un proyecto que no aparece en 02. |
| `project` | Texto | TeamProjectReference.name o projectRef.name | Nombre del proyecto. Se recupera por project_id cuando procede. Puede cambiar o faltar. |
| `description` | Texto | TeamProjectReference.description o GraphGroup.description | Descripción libre de proyecto o grupo. Puede estar vacía. |
| `state` | Texto | TeamProjectReference.state | Estado del proyecto. stateFilter=all excluye eliminados. |
| `visibility` | Texto | TeamProjectReference.visibility | Visibilidad declarada, por ejemplo private o public. No enumera quién puede leer. |
| `last_update_utc` | Fecha UTC | TeamProjectReference.lastUpdateTime | Última actualización reportada para el proyecto. No mide actividad de un usuario. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 03_groups.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `group_id` | UUID | GroupEntitlement.id o Storage Keys.value | ID del grupo en Azure DevOps. Puede faltar si no se logra resolver la clave. |
| `descriptor` | Texto | Graph.descriptor o UserEntitlement.user.descriptor | Clave de relaciones Graph. En ACL se usa la traducción de Identities.subjectDescriptor o una coincidencia exacta. Puede faltar. |
| `name` | Texto | Graph.displayName o UserEntitlement.user.displayName | Nombre visible. Puede repetirse y cambiar. |
| `principal_name` | Texto | Graph.principalName o user.principalName | Nombre principal completo. En grupos puede incluir el ámbito y en servicios puede ser un ID. |
| `description` | Texto | TeamProjectReference.description o GraphGroup.description | Descripción libre de proyecto o grupo. Puede estar vacía. |
| `origin` | Texto | Graph.origin o user.origin | Proveedor de identidad, por ejemplo aad, msa o vsts. No identifica la fuente de la licencia. |
| `origin_id` | Texto | Graph.originId o user.originId | Identificador en el proveedor. Puede cambiar si se revincula la identidad. |
| `domain` | Texto | Graph.domain | Contenedor de origen, por ejemplo URI de proyecto, tenant o Build. Su formato depende del proveedor. |
| `scope` | Texto | GraphGroup.domain y origin | proyecto para Classification/TeamProject, organizacion para Framework/IdentityDomain en VSTS. desconocido en otros casos. Heurística de alcance. |
| `project_id` | UUID | TeamProjectReference.id, projectRef.id o sufijo del dominio TeamProject | ID del proyecto en minúsculas. Un grupo puede referirse a un proyecto que no aparece en 02. |
| `project` | Texto | TeamProjectReference.name o projectRef.name | Nombre del proyecto. Se recupera por project_id cuando procede. Puede cambiar o faltar. |
| `classification` | Texto | GraphGroup.origin y displayName | entra, nativo_probable, posible_personalizado o desconocido. La clasificación local por nombre requiere validación, especialmente con equipos y nombres traducidos. |
| `requires_ms_graph` | Booleano | origin aad del grupo o de algún grupo de la ruta | True señala conciliación futura. False solo describe la ruta observada. Vacío si no hay ruta que evaluar. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 04_memberships.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `member_descriptor` | Texto | GraphMembership.memberDescriptor | Descriptor inicial de la relación. Puede ser una referencia sin resolver. |
| `member_id` | UUID | Cruce por member_descriptor con 01, 03 o 07 | ID del sujeto inicial. Vacío si no se conoce. |
| `member_kind` | Texto | Cruce con Graph y clasificación local | user, group, service_principal, build_service, service, probable_service o unknown. El subtipo puede ser incierto. |
| `member_name` | Texto | displayName del miembro inicial | Nombre de referencia. Vacío si no se pudo resolver. |
| `group_descriptor` | Texto | GraphMembership.containerDescriptor o GroupEntitlement.group.descriptor | Grupo destino de la ruta o de la regla. Los roles de projectEntitlements carecen de descriptor de grupo. |
| `group_id` | UUID | GroupEntitlement.id o Storage Keys.value | ID del grupo en Azure DevOps. Puede faltar si no se logra resolver la clave. |
| `group` | Texto | GraphGroup.displayName o ProjectEntitlement.group.displayName | Nombre del grupo o del rol asociado. El nombre de rol no proporciona una unión inequívoca con 03. |
| `membership` | Texto | Longitud de la ruta Graph | directa si hay un vínculo, indirecta si hay varios. no_determinada para una fila de entitlement sin ruta. |
| `depth` | Entero | Cantidad de enlaces en path | Profundidad de esta ruta concreta. Puede haber rutas más cortas al mismo grupo. |
| `path` | Texto | Secuencia de descriptores observados | Desde el sujeto hasta el grupo, separados por > con espacios. Vacío cuando la API no entrega la ruta. |
| `resolution` | Texto | Validación de la ruta de membresía | ruta_visible, conciliar_entra, identidad_sin_resolver o ciclo. No determina permisos efectivos. |
| `requires_ms_graph` | Booleano | origin aad del grupo o de algún grupo de la ruta | True señala conciliación futura. False solo describe la ruta observada. Vacío si no hay ruta que evaluar. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 05_project_access.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `user_id` | UUID | UserEntitlement.id o Storage Keys.value | ID de la cuenta en la organización. Puede faltar si se deniega la resolución. |
| `descriptor` | Texto | Graph.descriptor o UserEntitlement.user.descriptor | Clave de relaciones Graph. En ACL se usa la traducción de Identities.subjectDescriptor o una coincidencia exacta. Puede faltar. |
| `name` | Texto | Graph.displayName o UserEntitlement.user.displayName | Nombre visible. Puede repetirse y cambiar. |
| `email` | Texto | Graph.mailAddress o UserEntitlement.user.mailAddress | Correo registrado. Puede faltar o diferir del UPN. |
| `project_id` | UUID | TeamProjectReference.id, projectRef.id o sufijo del dominio TeamProject | ID del proyecto en minúsculas. Un grupo puede referirse a un proyecto que no aparece en 02. |
| `project` | Texto | TeamProjectReference.name o projectRef.name | Nombre del proyecto. Se recupera por project_id cuando procede. Puede cambiar o faltar. |
| `group_descriptor` | Texto | GraphMembership.containerDescriptor o GroupEntitlement.group.descriptor | Grupo destino de la ruta o de la regla. Los roles de projectEntitlements carecen de descriptor de grupo. |
| `group` | Texto | GraphGroup.displayName o ProjectEntitlement.group.displayName | Nombre del grupo o del rol asociado. El nombre de rol no proporciona una unión inequívoca con 03. |
| `role` | Texto | ProjectEntitlement.group.groupType | Rol reportado, por ejemplo projectContributor o custom. No se deduce del nombre del grupo. |
| `license` | Texto | accessLevel o licenseRule | licenseDisplayName. En su ausencia, primer tipo distinto de none entre msdnLicenseType y accountLicenseType. En reglas es la licencia prevista. |
| `license_assignment` | Texto | accessLevel.assignmentSource | Origen de asignación de licencia. groupRule identifica regla. unknown y none dejan la procedencia sin determinar. |
| `assignment_source` | Texto | ProjectEntitlement.assignmentSource o marcador local graph | Origen de la asignación de proyecto. graph indica una relación de grupo observada, sin atribuir una regla específica. |
| `membership` | Texto | Longitud de la ruta Graph | directa si hay un vínculo, indirecta si hay varios. no_determinada para una fila de entitlement sin ruta. |
| `project_inheritance` | Texto | ProjectEntitlement.projectPermissionInherited | inherited, notInherited o notSet si se informa. No expresa el número de grupos de la ruta. |
| `last_org_access_utc` | Fecha UTC | UserEntitlement o ServicePrincipalEntitlement.lastAccessedDate | Último acceso a la organización. Nunca mide actividad por proyecto. Los centinelas quedan vacíos. |
| `evidence` | Texto | Fuente local de la fila | entitlement para la asignación por API o membresia para una ruta Graph. Las dos pueden corresponder al mismo acceso. |
| `resolution` | Texto | Resultado de comparar el entitlement y las rutas de la cuenta | conciliado, ruta_visible, asignacion_no_heredada, conciliar_entra, asignacion_sin_ruta, proyecto_sin_identificar o cobertura_insuficiente. Describe esta evidencia. |
| `requires_ms_graph` | Booleano | Grupos AAD de la ruta o conjunto de rutas compatibles | Para una ruta, True si atraviesa Entra. Para una asignación emparejada, True si todas las rutas compatibles dependen de Entra. Vacío si no se pudo emparejar. |
| `path` | Texto | Secuencia de descriptores observados | Desde el sujeto hasta el grupo, separados por > con espacios. Vacío cuando la API no entrega la ruta. |
| `source_resolution` | Texto | Interpretación previa al cruce, calculada localmente | Para entitlement, reportado_sin_ruta si hay origen declarado o notInherited, y origen_desconocido en los demás casos. Para Graph, ruta_visible o conciliar_entra. Conserva el diagnóstico original. |
| `normalized_role` | Texto | groupType o identificación local de grupo VSTS único del proyecto | projectReader, projectContributor o projectAdministrator. Vacío en grupos ambiguos o roles no reconocidos. |
| `matched_group_descriptor` | Texto | Cruce de descriptor de cuenta, ID de proyecto, rol y ruta | Grupo de destino compartido por las evidencias compatibles. Vacío sin cruce. No prueba causalidad. La etiqueta original se conserva en group. |
| `project_resolution` | Texto | Consolidación de las resoluciones para la cuenta y el proyecto | Estado de revisión común a sus evidencias. Una ruta emparejada se representa por la resolución de su asignación. Los datos incompletos y los roles pendientes tienen prioridad sobre las coincidencias. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 06_group_rules.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `rule_id` | UUID | GroupEntitlement.id | Identificador de la entrada, correspondiente al ID del grupo. Puede repetirse por proyecto o rol. |
| `group_descriptor` | Texto | GraphMembership.containerDescriptor o GroupEntitlement.group.descriptor | Grupo destino de la ruta o de la regla. Los roles de projectEntitlements carecen de descriptor de grupo. |
| `group` | Texto | GraphGroup.displayName o ProjectEntitlement.group.displayName | Nombre del grupo o del rol asociado. El nombre de rol no proporciona una unión inequívoca con 03. |
| `license` | Texto | accessLevel o licenseRule | licenseDisplayName. En su ausencia, primer tipo distinto de none entre msdnLicenseType y accountLicenseType. En reglas es la licencia prevista. |
| `account_license` | Texto | accessLevel.accountLicenseType o licenseRule.accountLicenseType | Tipo de licencia de cuenta. Puede valer none si se usa otra fuente. |
| `msdn_license` | Texto | accessLevel.msdnLicenseType o licenseRule.msdnLicenseType | Tipo de suscripción. Puede valer none. |
| `licensing_source` | Texto | accessLevel.licensingSource o licenseRule.licensingSource | Fuente comercial, por ejemplo account o msdn. Distinta del método de asignación. |
| `project_id` | UUID | TeamProjectReference.id, projectRef.id o sufijo del dominio TeamProject | ID del proyecto en minúsculas. Un grupo puede referirse a un proyecto que no aparece en 02. |
| `project` | Texto | TeamProjectReference.name o projectRef.name | Nombre del proyecto. Se recupera por project_id cuando procede. Puede cambiar o faltar. |
| `role` | Texto | ProjectEntitlement.group.groupType | Rol reportado, por ejemplo projectContributor o custom. No se deduce del nombre del grupo. |
| `role_name` | Texto | ProjectEntitlement.group.displayName | Nombre visible del rol de la regla. Puede faltar cuando la regla solo concede licencia. |
| `status` | Texto | GroupEntitlement.status | Estado de aplicación de la regla, por ejemplo applied, applyPending, incompatible o unableToApply. No acredita la asignación individual. |
| `last_executed_utc` | Fecha UTC | GroupEntitlement.lastExecuted | Última ejecución incluso si falló o no hizo cambios. |
| `requires_ms_graph` | Booleano | origin aad del grupo o de algún grupo de la ruta | True señala conciliación futura. False solo describe la ruta observada. Vacío si no hay ruta que evaluar. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 07_service_identities.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `identity_id` | UUID | Storage Keys.value o UserEntitlement.id | ID en Azure DevOps. Distinto de application_id y origin_id. |
| `descriptor` | Texto | Graph.descriptor o UserEntitlement.user.descriptor | Clave de relaciones Graph. En ACL se usa la traducción de Identities.subjectDescriptor o una coincidencia exacta. Puede faltar. |
| `name` | Texto | Graph.displayName o UserEntitlement.user.displayName | Nombre visible. Puede repetirse y cambiar. |
| `principal_name` | Texto | Graph.principalName o user.principalName | Nombre principal completo. En grupos puede incluir el ámbito y en servicios puede ser un ID. |
| `email` | Texto | Graph.mailAddress o UserEntitlement.user.mailAddress | Correo registrado. Puede faltar o diferir del UPN. |
| `kind` | Texto | Graph Service Principals, subjectKind, dominio y descriptor | service_principal, build_service para VSTS Build, service para prefijo svc. o probable_service para VSTS LOCAL AUTHORITY. Las identidades administradas requieren conciliación. |
| `origin` | Texto | Graph.origin o user.origin | Proveedor de identidad, por ejemplo aad, msa o vsts. No identifica la fuente de la licencia. |
| `origin_id` | Texto | Graph.originId o user.originId | Identificador en el proveedor. Puede cambiar si se revincula la identidad. |
| `application_id` | Texto | GraphServicePrincipal.applicationId | ID de aplicación cuando existe. Puede estar vacío en identidades internas. |
| `domain` | Texto | Graph.domain | Contenedor de origen, por ejemplo URI de proyecto, tenant o Build. Su formato depende del proveedor. |
| `meta_type` | Texto | Graph.metaType o ServicePrincipalEntitlement.servicePrincipal.metaType | Subtipo del proveedor, por ejemplo member, guest o application. Puede faltar. |
| `ado_status` | Texto | accessLevel.status | Estado en Azure DevOps, por ejemplo active, disabled, pending o pendingDisabled. Puede faltar sin entitlement. |
| `license` | Texto | accessLevel o licenseRule | licenseDisplayName. En su ausencia, primer tipo distinto de none entre msdnLicenseType y accountLicenseType. En reglas es la licencia prevista. |
| `license_assignment` | Texto | accessLevel.assignmentSource | Origen de asignación de licencia. groupRule identifica regla. unknown y none dejan la procedencia sin determinar. |
| `last_org_access_utc` | Fecha UTC | UserEntitlement o ServicePrincipalEntitlement.lastAccessedDate | Último acceso a la organización. Nunca mide actividad por proyecto. Los centinelas quedan vacíos. |
| `project_ids` | Lista de UUID | projectEntitlements[].projectRef.id del servicio | Proyectos informados, separados por barra vertical. Las rutas por grupo se consultan por separado en 04. |
| `rule_ids` | Lista de UUID | groupAssignments[].id | Reglas asociadas informadas por la API, separadas por barra vertical. Una lista vacía puede deberse a falta de datos. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 08_permissions.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `category` | Texto | NAMESPACES y nombre de acción | Área del espacio. politicas_ramas representa acciones de políticas Git. library incluye más recursos que los grupos de variables. |
| `namespace_id` | UUID | SecurityNamespaceDescription.namespaceId | Identificador del espacio consultado. Se limita al catálogo seleccionado en el script. |
| `namespace` | Texto | SecurityNamespaceDescription.name | Nombre del espacio de seguridad que define las acciones. |
| `resource_token` | Texto | AccessControlList.token | Identificador del recurso dentro del espacio. Su sintaxis varía. No es una credencial de autenticación. |
| `acl_descriptor` | Texto | Clave de AccessControlList.acesDictionary | Identidad original de la entrada. Puede usar un formato diferente del descriptor Graph. |
| `descriptor` | Texto | Graph.descriptor o UserEntitlement.user.descriptor | Clave de relaciones Graph. En ACL se usa la traducción de Identities.subjectDescriptor o una coincidencia exacta. Puede faltar. |
| `subject_name` | Texto | Cruce del descriptor resuelto con Graph.displayName | Nombre del titular de la entrada. Vacío si el descriptor no se resuelve o el sujeto no está visible. |
| `action` | Texto | SecurityNamespaceDescription.actions[].name | Nombre técnico de la acción. Su significado depende del espacio. |
| `action_display` | Texto | actions[].displayName | Etiqueta provista por Azure DevOps. Puede estar localizada. |
| `bit` | Entero | actions[].bit | Valor de máscara de la acción dentro del espacio. No es su posición ordinal. |
| `priority` | Booleano | Comparación con PRIORITY | True destaca acciones de administración, edición, borrado de definiciones o excepción de políticas. Es un filtro de revisión. |
| `explicit` | Texto | Bits de allow y deny de la ACE | Estado explícito de esta acción en el recurso. No incluye herencia. |
| `inherited` | Texto | Bits de extendedInfo.inheritedAllow e inheritedDeny | Herencia reportada para la entrada. No se reconstruye si falta. |
| `effective_reported` | Texto | Bits de extendedInfo.effectiveAllow y effectiveDeny | Efectivo devuelto por el servidor para esta entrada. No se sintetiza usando otras columnas ni rutas. |
| `inherit_permissions` | Booleano | AccessControlList.inheritPermissions | La ACL admite herencia desde sus padres. No demuestra la herencia de una acción particular. |
| `allow` | Entero | AccessControlEntry.allow | Máscara de concesiones explícitas. Vacío si no se recibió. |
| `deny` | Entero | AccessControlEntry.deny | Máscara de denegaciones explícitas. Vacío si no se recibió. |
| `inherited_allow` | Entero | extendedInfo.inheritedAllow | Máscara de concesiones heredadas reportadas. La ausencia no equivale a cero. |
| `inherited_deny` | Entero | extendedInfo.inheritedDeny | Máscara de denegaciones heredadas reportadas. La ausencia no equivale a cero. |
| `effective_allow` | Entero | extendedInfo.effectiveAllow | Máscara de concesiones efectivas reportadas por el servidor. Puede faltar. |
| `effective_deny` | Entero | extendedInfo.effectiveDeny | Máscara de denegaciones efectivas reportadas por el servidor. Puede faltar. |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

## 09_findings.csv

| Campo | Tipo | Origen | Significado y límites |
|---|---|---|---|
| `classification` | Texto | Clasificación local | candidato_a_revision, informativo o cobertura_parcial. Los fallos de consulta y truncamientos se muestran aparte. Ningún valor confirma incumplimiento. |
| `code` | Texto | Regla local de revisión o control de cobertura | Motivo legible para filtrar. Un mismo sujeto puede tener varios motivos. |
| `subject` | Texto | Sujeto de la comprobación o fuente de la consulta | Descriptor, identificador o nombre de operación, según code. Puede no resolverse. |
| `related` | Texto | Contexto de la comprobación | Grupo, proyecto, recurso, licencia, fecha, estado o referencia relacionada. Opcional. |
| `detail` | Texto | Mensaje local, recuento de rutas, datos de identidad o acción de ACL | Explica la observación. En riesgos puede señalar metaType guest o inactividad superior al umbral. Se omiten cuerpos de error y credenciales. |
| `category` | Texto | Clasificación local según motivo y tipo de grupo | riesgos_acceso, revision_accesos, optimizacion o informacion_calidad. Para grupos sin miembros, solo los posiblemente personalizados se clasifican en optimizacion. |
| `requires_review` | Booleano | Regla local de atención | True para candidato_a_revision, incluidos los casos técnicos que merecen revisión. False para informativos y cobertura_parcial. Las incidencias de cobertura tienen un indicador separado. Véanse los [criterios del panel](README.md#cómo-priorizar-los-hallazgos). |
| `organization` | Texto | Argumento organizacion | Nombre de la organización consultada. Para comparar ejecuciones conserva también la fecha. |
| `extracted_utc` | Fecha UTC | Reloj local al inicio de la ejecución | Fecha común a todos los archivos de la ejecución. Los datos pueden cambiar durante la lectura. |

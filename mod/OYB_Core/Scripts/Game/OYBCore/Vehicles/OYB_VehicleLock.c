// Vehicle lock, with the same rules players know from WCS_VehicleLock:
//  - A vehicle bought at a depot belongs to the buyer and starts locked. One a
//    Game Master places belongs to that GM, unlocked. Others have no owner.
//  - The owner gets "Lock vehicle" / "Unlock vehicle" at the driver's door and
//    the driver's seat (Prefabs/Vehicles/Core/Vehicle_Base.et).
//  - Locked keeps out players of the owner's own side only: enemies can still
//    take it. The owner's squad, players the owner gave access to ("Give
//    vehicle access" on a teammate, Prefabs/Characters/Core/Character_Base.et)
//    and admins / Game Masters can always use it.
//  - Locked covers getting in, changing seats, doors, taking the controls, the
//    vehicle's storage, its supplies and its support stations (repair, refuel,
//    rearm, heal). Anyone locked out who still ends up inside is put out.
//  - Ownership, the lock and given access end when the owner dies or leaves.
//  - Locking and unlocking click like a key turning (the vehicle's own
//    ignition key sounds, SOUND_VEHICLE_IGNITIONKEY_ON / _OFF), heard nearby.
//  - AI on the owner's side won't use a locked vehicle either.
// The state lives on the SCR_VehicleSpawnProtectionComponent every vehicle has.
class OYB_VehicleLock
{
	protected static ref OYB_VehicleLock s_Instance;

	// Owner player id -> their vehicles (server and clients, kept from the replicated owner).
	protected ref map<int, ref array<IEntity>> m_mOwned = new map<int, ref array<IEntity>>();
	// Server: owner player id -> player ids they gave access to.
	protected ref map<int, ref array<int>> m_mAccess = new map<int, ref array<int>>();

	static OYB_VehicleLock Get()
	{
		if (!s_Instance)
			s_Instance = new OYB_VehicleLock();

		return s_Instance;
	}

	static SCR_VehicleSpawnProtectionComponent StateOf(IEntity entity)
	{
		IEntity vehicle = SCR_EntityHelper.GetMainParent(entity, true);
		if (!vehicle)
			return null;

		return SCR_VehicleSpawnProtectionComponent.Cast(vehicle.FindComponent(SCR_VehicleSpawnProtectionComponent));
	}

	// True when user may not use the vehicle that entity belongs to (the vehicle itself or a part of it).
	static bool LockedFor(IEntity entity, IEntity user)
	{
		if (!entity || !user)
			return false;

		SCR_VehicleSpawnProtectionComponent state = StateOf(entity);
		return state && state.OYB_IsLockedFor(user);
	}

	// Same, for an inventory item or storage: walks up to the vehicle, stopping at a character.
	static bool StorageLockedFor(IEntity entity, IEntity user)
	{
		IEntity e = entity;
		while (e)
		{
			if (ChimeraCharacter.Cast(e))
				return false;

			SCR_VehicleSpawnProtectionComponent state = SCR_VehicleSpawnProtectionComponent.Cast(e.FindComponent(SCR_VehicleSpawnProtectionComponent));
			if (state)
				return state.OYB_IsLockedFor(user);

			e = e.GetParent();
		}

		return false;
	}

	// Called from the component when its owner changes (server and clients).
	void Track(IEntity vehicle, int oldOwner, int newOwner)
	{
		array<IEntity> list = m_mOwned.Get(oldOwner);
		if (list)
			list.RemoveItem(vehicle);

		if (newOwner <= 0)
			return;

		list = m_mOwned.Get(newOwner);
		if (!list)
		{
			list = {};
			m_mOwned.Set(newOwner, list);
		}
		if (!list.Contains(vehicle))
			list.Insert(vehicle);
	}

	bool OwnsAny(int playerId)
	{
		array<IEntity> list = m_mOwned.Get(playerId);
		if (!list)
			return false;

		foreach (IEntity vehicle : list)
		{
			if (vehicle)
				return true;
		}

		return false;
	}

	// Has owner given player access? Read from any of the owner's vehicles, so clients know too.
	bool HasAccess(int owner, int player)
	{
		array<IEntity> list = m_mOwned.Get(owner);
		if (!list)
			return false;

		foreach (IEntity vehicle : list)
		{
			SCR_VehicleSpawnProtectionComponent state = StateOf(vehicle);
			if (state)
				return state.OYB_AccessListed(player);
		}

		return false;
	}

	// Server.
	void SetOwner(IEntity vehicle, int playerId, bool locked)
	{
		SCR_VehicleSpawnProtectionComponent state = StateOf(vehicle);
		if (!state || playerId <= 0)
			return;

		IEntity character = GetGame().GetPlayerManager().GetPlayerControlledEntity(playerId);
		SCR_ChimeraCharacter chimera = SCR_ChimeraCharacter.Cast(character);
		if (!chimera || !chimera.GetFaction())
			return;

		state.OYB_SetState(playerId, chimera.GetFaction().GetFactionKey(), locked, AccessText(playerId));
	}

	// Server: the owner died or left.
	void Release(int playerId)
	{
		m_mAccess.Remove(playerId);
		array<IEntity> list = m_mOwned.Get(playerId);
		if (!list)
			return;

		array<IEntity> copy = {};
		copy.Copy(list);
		foreach (IEntity vehicle : copy)
		{
			SCR_VehicleSpawnProtectionComponent state = StateOf(vehicle);
			if (state && state.OYB_GetOwner() == playerId)
				state.OYB_SetState(0, "", false, "");
		}
		m_mOwned.Remove(playerId);
	}

	// Server: owner gives player access, or takes it back.
	void ToggleAccess(int owner, int player)
	{
		if (owner <= 0 || player <= 0 || owner == player)
			return;

		array<int> list = m_mAccess.Get(owner);
		if (!list)
		{
			list = {};
			m_mAccess.Set(owner, list);
		}

		bool given = !list.Contains(player);
		if (given)
			list.Insert(player);
		else
			list.RemoveItem(player);

		string text = AccessText(owner);
		array<IEntity> vehicles = m_mOwned.Get(owner);
		if (vehicles)
		{
			foreach (IEntity vehicle : vehicles)
			{
				SCR_VehicleSpawnProtectionComponent state = StateOf(vehicle);
				if (state)
					state.OYB_SetAccess(text);
			}
		}

		PlayerManager players = GetGame().GetPlayerManager();
		if (given)
		{
			Tell(owner, string.Format("%1 can now use your vehicles.", players.GetPlayerName(player)));
			Tell(player, string.Format("%1 gave you access to their vehicles.", players.GetPlayerName(owner)));
		}
		else
		{
			Tell(owner, string.Format("%1 can no longer use your locked vehicles.", players.GetPlayerName(player)));
			Tell(player, string.Format("%1 took back your access to their vehicles.", players.GetPlayerName(owner)));
		}
	}

	protected string AccessText(int owner)
	{
		array<int> list = m_mAccess.Get(owner);
		if (!list || list.IsEmpty())
			return string.Empty;

		return "," + SCR_StringHelper.Join(",", list) + ",";
	}

	void Tell(int playerId, string text)
	{
		SCR_PlayerController controller = SCR_PlayerController.Cast(GetGame().GetPlayerManager().GetPlayerController(playerId));
		if (controller)
			controller.OYB_SendPlayerHint(text, "Vehicle lock", 5);
	}
}

modded class SCR_VehicleSpawnProtectionComponent
{
	[RplProp(onRplName: "OYB_OnOwnerReplicated")]
	protected int m_iOYBOwner;
	[RplProp()]
	protected string m_sOYBFaction;
	[RplProp(onRplName: "OYB_OnLockReplicated")]
	protected bool m_bOYBLocked;
	// Player ids the owner gave access to, as ",4,17," (empty: none).
	[RplProp()]
	protected string m_sOYBAccess;

	protected int m_iOYBTrackedOwner;
	protected int m_iOYBCreated;

	override void OnPostInit(IEntity owner)
	{
		super.OnPostInit(owner);
		m_iOYBCreated = System.GetTickCount();
	}

	// Clients hear the click when the lock changes, not when the vehicle first streams in.
	protected void OYB_OnLockReplicated()
	{
		if (System.GetTickCount() - m_iOYBCreated > 3000)
			OYB_PlayLockSound(m_bOYBLocked);
	}

	protected void OYB_PlayLockSound(bool locked)
	{
		if (RplSession.Mode() == RplMode.Dedicated)
			return;

		SoundComponent sound = SoundComponent.Cast(GetOwner().FindComponent(SoundComponent));
		if (!sound)
			return;

		if (locked)
			sound.SoundEvent("SOUND_VEHICLE_IGNITIONKEY_ON");
		else
			sound.SoundEvent("SOUND_VEHICLE_IGNITIONKEY_OFF");
	}

	int OYB_GetOwner()
	{
		return m_iOYBOwner;
	}

	bool OYB_IsLocked()
	{
		return m_bOYBLocked && m_iOYBOwner > 0;
	}

	bool OYB_AccessListed(int playerId)
	{
		return !m_sOYBAccess.IsEmpty() && m_sOYBAccess.Contains("," + playerId + ",");
	}

	// Server.
	void OYB_SetState(int owner, string faction, bool locked, string access)
	{
		bool click = locked != m_bOYBLocked;
		m_iOYBOwner = owner;
		m_sOYBFaction = faction;
		m_bOYBLocked = locked;
		m_sOYBAccess = access;
		Replication.BumpMe();
		OYB_OnOwnerReplicated();
		if (click)
			OYB_PlayLockSound(locked);
	}

	// Server.
	void OYB_SetLocked(bool locked)
	{
		m_bOYBLocked = locked;
		Replication.BumpMe();
		OYB_PlayLockSound(locked);
	}

	// Server.
	void OYB_SetAccess(string access)
	{
		m_sOYBAccess = access;
		Replication.BumpMe();
	}

	protected void OYB_OnOwnerReplicated()
	{
		if (m_iOYBTrackedOwner == m_iOYBOwner)
			return;

		OYB_VehicleLock.Get().Track(GetOwner(), m_iOYBTrackedOwner, m_iOYBOwner);
		m_iOYBTrackedOwner = m_iOYBOwner;
	}

	bool OYB_IsLockedFor(IEntity user)
	{
		if (!OYB_IsLocked() || !user)
			return false;

		SCR_ChimeraCharacter character = SCR_ChimeraCharacter.Cast(user);
		if (!character)
			return false;

		// Only the owner's own side is kept out.
		Faction faction = character.GetFaction();
		if (faction && faction.GetFactionKey() != m_sOYBFaction)
			return false;

		int playerId = GetGame().GetPlayerManager().GetPlayerIdFromControlledEntity(character);
		if (playerId == m_iOYBOwner || OYB_AccessListed(playerId))
			return false;

		if (playerId > 0)
		{
			if (SCR_Global.IsAdmin(playerId) || GetGame().GetPlayerManager().HasPlayerRole(playerId, EPlayerRole.GAME_MASTER))
				return false;

			SCR_GroupsManagerComponent groups = SCR_GroupsManagerComponent.GetInstance();
			if (groups)
			{
				SCR_AIGroup ownerGroup = groups.GetPlayerGroup(m_iOYBOwner);
				if (ownerGroup && ownerGroup.IsPlayerInGroup(playerId))
					return false;
			}
		}

		return true;
	}

	override protected void OnDelete(IEntity owner)
	{
		if (m_iOYBTrackedOwner > 0)
			OYB_VehicleLock.Get().Track(owner, m_iOYBTrackedOwner, 0);

		super.OnDelete(owner);
	}
}

// Getting in and changing seats ask the vehicle's lock component (SCR_BaseLockComponent or the spawn
// protection one, whichever the vehicle finds first), so both answer for the OYB lock too.
modded class SCR_BaseLockComponent
{
	override bool IsLocked(IEntity user, BaseCompartmentSlot compartmentSlot)
	{
		if (super.IsLocked(user, compartmentSlot))
			return true;

		return OYB_VehicleLock.LockedFor(GetOwner(), user);
	}

	override LocalizedString GetCannotPerformReason(IEntity user)
	{
		if (OYB_VehicleLock.LockedFor(GetOwner(), user))
			return "Vehicle is locked";

		return super.GetCannotPerformReason(user);
	}
}

// "Lock vehicle" / "Unlock vehicle", for the owner, at the driver's door and seat.
class OYB_ToggleVehicleLockAction : ScriptedUserAction
{
	protected int m_iLastToggle = -10000;

	protected SCR_VehicleSpawnProtectionComponent State()
	{
		return OYB_VehicleLock.StateOf(GetOwner());
	}

	protected bool Destroyed()
	{
		IEntity vehicle = SCR_EntityHelper.GetMainParent(GetOwner(), true);
		if (!vehicle)
			return true;

		DamageManagerComponent damage = DamageManagerComponent.Cast(vehicle.FindComponent(DamageManagerComponent));
		return damage && damage.GetState() == EDamageState.DESTROYED;
	}

	override bool CanBeShownScript(IEntity user)
	{
		SCR_VehicleSpawnProtectionComponent state = State();
		if (!state || state.OYB_GetOwner() <= 0 || Destroyed())
			return false;

		return GetGame().GetPlayerManager().GetPlayerIdFromControlledEntity(user) == state.OYB_GetOwner();
	}

	override bool CanBePerformedScript(IEntity user)
	{
		return true;
	}

	override bool GetActionNameScript(out string outName)
	{
		SCR_VehicleSpawnProtectionComponent state = State();
		if (!state)
			return false;

		if (state.OYB_IsLocked())
			outName = "Unlock vehicle";
		else
			outName = "Lock vehicle";

		return true;
	}

	override bool CanBroadcastScript()
	{
		return false;
	}

	override void PerformAction(IEntity pOwnerEntity, IEntity pUserEntity)
	{
		if (!Replication.IsServer())
			return;

		SCR_VehicleSpawnProtectionComponent state = State();
		int playerId = GetGame().GetPlayerManager().GetPlayerIdFromControlledEntity(pUserEntity);
		if (!state || playerId <= 0 || playerId != state.OYB_GetOwner())
			return;

		int now = System.GetTickCount();
		if (now - m_iLastToggle < 1000)
			return;

		m_iLastToggle = now;
		bool locked = !state.OYB_IsLocked();
		state.OYB_SetLocked(locked);
		if (locked)
			OYB_VehicleLock.Get().Tell(playerId, "Vehicle locked. Your squad and players you gave access can still use it.");
		else
			OYB_VehicleLock.Get().Tell(playerId, "Vehicle unlocked.");
	}
}

// "Give vehicle access" / "Remove vehicle access", on a teammate, for players who own a vehicle.
class OYB_GiveVehicleAccessAction : ScriptedUserAction
{
	override bool CanBeShownScript(IEntity user)
	{
		IEntity target = GetOwner();
		if (!target || user == target)
			return false;

		PlayerManager players = GetGame().GetPlayerManager();
		int me = players.GetPlayerIdFromControlledEntity(user);
		int them = players.GetPlayerIdFromControlledEntity(target);
		if (me <= 0 || them <= 0 || !OYB_VehicleLock.Get().OwnsAny(me))
			return false;

		SCR_ChimeraCharacter a = SCR_ChimeraCharacter.Cast(user);
		SCR_ChimeraCharacter b = SCR_ChimeraCharacter.Cast(target);
		return a && b && a.GetFaction() && a.GetFaction() == b.GetFaction();
	}

	override bool CanBePerformedScript(IEntity user)
	{
		return true;
	}

	override bool GetActionNameScript(out string outName)
	{
		PlayerManager players = GetGame().GetPlayerManager();
		int me = SCR_PlayerController.GetLocalPlayerId();
		int them = players.GetPlayerIdFromControlledEntity(GetOwner());
		if (OYB_VehicleLock.Get().HasAccess(me, them))
			outName = "Remove vehicle access";
		else
			outName = "Give vehicle access";

		return true;
	}

	override bool CanBroadcastScript()
	{
		return false;
	}

	override void PerformAction(IEntity pOwnerEntity, IEntity pUserEntity)
	{
		if (!Replication.IsServer())
			return;

		PlayerManager players = GetGame().GetPlayerManager();
		OYB_VehicleLock.Get().ToggleAccess(players.GetPlayerIdFromControlledEntity(pUserEntity), players.GetPlayerIdFromControlledEntity(pOwnerEntity));
	}
}

// Depot vehicles go to the buyer, locked.
modded class SCR_CatalogEntitySpawnerComponent
{
	override protected void LockSpawnedVehicle(notnull IEntity owningUser)
	{
		super.LockSpawnedVehicle(owningUser);

		if (m_SpawnedEntity)
			OYB_VehicleLock.Get().SetOwner(m_SpawnedEntity, GetGame().GetPlayerManager().GetPlayerIdFromControlledEntity(owningUser), true);
	}
}

// Vehicles a Game Master places go to that GM, unlocked (only if the GM has a character on a side).
modded class SCR_PlacingEditorComponent
{
	override protected void OnEntityCreatedServer(array<SCR_EditableEntityComponent> entities)
	{
		super.OnEntityCreatedServer(entities);

		if (!entities || !GetManager())
			return;

		int playerId = GetManager().GetPlayerID();
		foreach (SCR_EditableEntityComponent entity : entities)
		{
			if (entity && entity.GetOwner() && entity.GetOwner().FindComponent(SCR_VehicleSpawnProtectionComponent))
				OYB_VehicleLock.Get().SetOwner(entity.GetOwner(), playerId, false);
		}
	}
}

modded class SCR_OpenVehicleDoorUserAction
{
	override bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.LockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

modded class SCR_VehicleTakeControlsAction
{
	override bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.LockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

modded class SCR_OpenVehicleStorageAction
{
	override bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.StorageLockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

modded class SCR_OpenTurretStorageAction
{
	override bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.StorageLockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

modded class SCR_ResourceContainerVehicleLoadAction
{
	override event bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.LockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

modded class SCR_ResourceContainerVehicleUnloadAction
{
	override event bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.LockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

modded class SCR_ResourceEntityRefundAction
{
	override event bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.LockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

modded class SCR_BaseUseSupportStationAction
{
	override bool CanBePerformedScript(IEntity user)
	{
		if (OYB_VehicleLock.LockedFor(GetOwner(), user))
		{
			SetCannotPerformReason("Vehicle is locked");
			return false;
		}

		return super.CanBePerformedScript(user);
	}
}

// Supplies carried by a locked vehicle can't be used by players it keeps out (building, arsenal...).
modded class SCR_ResourceComponent
{
	override bool CanBeUsedByCharacter(notnull SCR_ChimeraCharacter character)
	{
		if (OYB_VehicleLock.StorageLockedFor(GetOwner(), character))
			return false;

		return super.CanBeUsedByCharacter(character);
	}
}

// Server check on every item move in or out of a locked vehicle's storage.
modded class ScriptedInventoryStorageManagerComponent
{
	override protected bool HandleAccessValidation(InventoryStorageManagerComponent instigatorManager, IEntity item, EInventoryManagerOperation operation)
	{
		if (instigatorManager && OYB_VehicleLock.StorageLockedFor(GetOwner(), instigatorManager.GetOwner()))
			return false;

		return super.HandleAccessValidation(instigatorManager, item, operation);
	}
}

// Anyone locked out who still ends up inside (moved in, swapped seats) is put out. Casualties being
// loaded by a medic are left alone.
modded class SCR_VehicleFactionAffiliationComponent
{
	override protected void OnCompartmentEntered(IEntity vehicle, IEntity occupant, BaseCompartmentSlot compartment, bool move)
	{
		super.OnCompartmentEntered(vehicle, occupant, compartment, move);

		if (!Replication.IsServer() || !OYB_VehicleLock.LockedFor(vehicle, occupant))
			return;

		ChimeraCharacter character = ChimeraCharacter.Cast(occupant);
		if (!character || !character.GetCharacterController() || character.GetCharacterController().GetLifeState() != ECharacterLifeState.ALIVE)
			return;

		GetGame().GetCallqueue().CallLater(OYB_PutOut, 500, false, vehicle, occupant, 0);
	}

	protected void OYB_PutOut(IEntity vehicle, IEntity occupant, int attempt)
	{
		ChimeraCharacter character = ChimeraCharacter.Cast(occupant);
		if (!vehicle || !character || !character.IsInVehicle() || !OYB_VehicleLock.LockedFor(vehicle, character))
			return;

		CompartmentAccessComponent access = character.GetCompartmentAccessComponent();
		if (!access)
			return;

		if (access.IsGettingIn() && attempt < 10)
		{
			GetGame().GetCallqueue().CallLater(OYB_PutOut, 500, false, vehicle, occupant, attempt + 1);
			return;
		}

		access.KickFromVehicle(-1);
		int playerId = GetGame().GetPlayerManager().GetPlayerIdFromControlledEntity(character);
		if (playerId > 0)
			OYB_VehicleLock.Get().Tell(playerId, "This vehicle is locked by its owner.");
	}
}

modded class SCR_BaseGameMode
{
	override protected void OnPlayerDisconnected(int playerId, KickCauseCode cause, int timeout)
	{
		super.OnPlayerDisconnected(playerId, cause, timeout);

		if (Replication.IsServer())
			OYB_VehicleLock.Get().Release(playerId);
	}

	override protected void OnPlayerKilled(int playerId, IEntity playerEntity, IEntity killerEntity, notnull Instigator killer)
	{
		super.OnPlayerKilled(playerId, playerEntity, killerEntity, killer);

		if (Replication.IsServer())
			OYB_VehicleLock.Get().Release(playerId);
	}
}

// AI keeps out of vehicles that are locked against it (on the owner's side and not in the owner's squad).
modded class SCR_AIGoalReaction_GetInVehicle
{
	override void PerformReaction(notnull SCR_AIUtilityComponent utility, SCR_AIMessageBase message)
	{
		SCR_AIMessage_GetIn msg = SCR_AIMessage_GetIn.Cast(message);
		if (msg && OYB_VehicleLock.LockedFor(msg.m_Vehicle, utility.m_OwnerEntity))
			return;

		super.PerformReaction(utility, message);
	}

	override void PerformReaction(notnull SCR_AIGroupUtilityComponent utility, SCR_AIMessageBase message)
	{
		SCR_AIMessage_GetIn msg = SCR_AIMessage_GetIn.Cast(message);
		if (msg && msg.m_Vehicle && utility.m_Owner)
		{
			array<AIAgent> agents = {};
			utility.m_Owner.GetAgents(agents);
			foreach (AIAgent agent : agents)
			{
				if (agent && OYB_VehicleLock.LockedFor(msg.m_Vehicle, agent.GetControlledEntity()))
					return;
			}
		}

		super.PerformReaction(utility, message);
	}
}
